"""Recherche hybride dans le corpus djibouti_law (PostgreSQL + pgvector).

1. Référence exacte d'abord : « article 12 (du Code du travail) » → recherche
   directe sur article_number, avant toute recherche sémantique.
2. Plein texte PostgreSQL (tsvector, configuration 'french') et similarité
   vectorielle (pgvector, distance cosinus), fusionnés par Reciprocal Rank
   Fusion : score = Σ 1 / (60 + rang) sur chaque liste.
3. Reranker optionnel (cross-encoder), puis classement final = pertinence +
   validité : abrogés exclus par défaut, modifiés signalés, filtre de date si
   la question en précise une.

Filtres TOUJOURS appliqués côté serveur, jamais fournis par le client :
articles `published`, corpus public (organization_id IS NULL). Ce module ne
lit que les tables legal_* : la collection Xeer (ChromaDB) n'y est jamais
accessible.
"""
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from app import config
from app.database import get_db
from app.rag.embeddings import Embedder, get_embedder, to_pgvector
from app.rag.reranker import Reranker, get_reranker

log = logging.getLogger("xeer.law.search")
CORPUS = "djibouti_law"
RRF_K = 60

_ARTICLE_REF_RE = re.compile(
    r"\b(?:article|art\.?)\s*(?P<num>premier|1er|\d+(?:\s*[-.]\s*\d+)*)"
    r"(?:\s*(?P<suf>bis|ter|quater|quinquies|sexies)\b)?", re.I)

_BASE_WHERE = (
    "a.validation_status = 'published' AND a.organization_id IS NULL "
    "AND d.organization_id IS NULL"
)


@dataclass
class SearchFilters:
    at_date: date | None = None
    include_repealed: bool = False
    # Phase 9 : domaines (repliés : minuscules, sans accents) de l'espace. Un
    # document SANS domaine reste toujours inclus ; seuls ceux classés dans un
    # autre domaine sont écartés.
    domains: tuple[str, ...] | None = None


@dataclass
class Hit:
    id: int
    row: dict
    similarity: float | None = None
    rrf: float = 0.0
    rerank_score: float | None = None
    exact: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def relevance(self) -> float:
        """Score présenté et seuillé : rerank si disponible, sinon similarité."""
        if self.rerank_score is not None:
            return self.rerank_score
        return self.similarity if self.similarity is not None else 0.0


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return re.sub(r"\s+", " ", "".join(c for c in text if not unicodedata.combining(c)))


def article_refs(query: str) -> list[str]:
    from app.ingest.law_parser import normalize_article_number

    return [normalize_article_number(m.group("num"), m.group("suf"))
            for m in _ARTICLE_REF_RE.finditer(query)]


_ACCENTED = "ÀÂÄÉÈÊËÎÏÔÖÙÛÜÇàâäéèêëîïôöùûüç"
_PLAIN = "AAAEEEEIIOOUUUCaaaeeeeiioouuuc"


def _where(filters: SearchFilters) -> tuple[str, list]:
    sql, params = _BASE_WHERE, []
    if not filters.include_repealed:
        sql += " AND a.legal_status <> 'repealed'"
    if filters.at_date:
        sql += (" AND (a.effective_from IS NULL OR a.effective_from <= ?)"
                " AND (a.effective_to IS NULL OR a.effective_to >= ?)")
        params += [filters.at_date, filters.at_date]
    if filters.domains:
        sql += (" AND (d.domain IS NULL OR btrim(d.domain) = '' OR lower(btrim(translate("
                f"d.domain, '{_ACCENTED}', '{_PLAIN}'))) = ANY(?))")
        params.append(list(filters.domains))
    return sql, params


def _matching_documents(db, query: str) -> list[int]:
    """Documents publiés nommés dans la question (« Code du travail », « Constitution »)."""
    folded = _fold(query)
    rows = db.execute(
        "SELECT DISTINCT d.id, d.title, d.document_id, d.document_type FROM legal_documents d "
        "JOIN legal_articles a ON a.document_id = d.id WHERE " + _BASE_WHERE).fetchall()
    found = []
    for r in rows:
        r = dict(r)
        title = _fold(r["title"])
        short = re.sub(r"\s+(de la republique|de djibouti|djiboutien(ne)?)\b.*$", "", title)
        if (title in folded or (len(short) > 6 and short in folded)
                or _fold(r["document_id"]).replace("-", " ") in folded
                or (r["document_type"] == "constitution" and "constitution" in folded)):
            found.append(r["id"])
    return found


def exact_hits(db, query: str, filters: SearchFilters) -> list[int]:
    refs = article_refs(query)
    if not refs:
        return []
    docs = _matching_documents(db, query)
    if docs and filters.domains:
        # Document nommé explicitement dans la question : le filtre d'espace ne
        # doit pas masquer ce que l'utilisateur demande précisément.
        filters = SearchFilters(at_date=filters.at_date,
                                include_repealed=filters.include_repealed)
    where, params = _where(filters)
    sql = (f"SELECT a.id FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id "
           f"WHERE {where} AND a.article_number = ANY(?)")
    params = params + [refs]
    if docs:
        sql += " AND a.document_id = ANY(?)"
        params.append(docs)
    sql += " ORDER BY a.document_id, a.position"
    return [dict(r)["id"] for r in db.execute(sql, params).fetchall()]


def vector_ranking(db, qvec: str, model: str, filters: SearchFilters, limit: int) -> list[int]:
    where, params = _where(filters)
    rows = db.execute(
        f"SELECT a.id FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id "
        f"WHERE {where} AND a.embedding IS NOT NULL AND a.embedding_model = ? "
        f"ORDER BY a.embedding <=> ?::vector LIMIT ?",
        params + [model, qvec, limit]).fetchall()
    return [dict(r)["id"] for r in rows]


def fulltext_ranking(db, query: str, filters: SearchFilters, limit: int) -> list[int]:
    where, params = _where(filters)
    # plainto_tsquery exige TOUS les mots (ET) : trop strict pour une question en
    # langage naturel. Les lexèmes sont recombinés en OU ; ts_rank_cd favorise
    # ensuite les passages qui en contiennent le plus.
    rows = db.execute(
        f"SELECT a.id FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id, "
        f"to_tsquery('french', replace(plainto_tsquery('french', ?)::text, ' & ', ' | ')) q "
        f"WHERE {where} AND a.tsv @@ q ORDER BY ts_rank_cd(a.tsv, q) DESC, a.id LIMIT ?",
        [query] + params + [limit]).fetchall()
    return [dict(r)["id"] for r in rows]


def rrf(rankings: list[list[int]], k: int = RRF_K) -> dict[int, float]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


def _details(db, ids: list[int], qvec: str, model: str) -> dict[int, dict]:
    if not ids:
        return {}
    rows = db.execute(
        "SELECT a.id, a.article_number, a.article_label, a.chunk_index, a.chunk_count, "
        "a.breadcrumb, a.text, a.page_number, a.page_end, a.legal_status, a.effective_from, "
        "a.effective_to, a.amendment_references, a.version_id, d.document_id AS document_slug, "
        "d.title AS document_title, d.official_reference, d.document_type, d.domain, v.source_file, "
        "d.issuing_authority, d.publication_date, v.file_format, "
        # Actes modificatifs enregistrés (phase 4) : « modifié / abrogé par … ».
        "(SELECT string_agg(md.title || COALESCE(', art. ' || m.amending_article_number, ''), "
        " ' ; ' ORDER BY m.id) FROM legal_amendments m "
        " JOIN legal_documents md ON md.id = m.amending_document_id "
        " WHERE m.target_article_id = a.id) AS amended_by, "
        "CASE WHEN a.embedding_model = ? THEN 1 - (a.embedding <=> ?::vector) END AS similarity "
        "FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id "
        "JOIN legal_document_versions v ON v.id = a.version_id WHERE a.id = ANY(?)",
        (model, qvec, ids)).fetchall()
    return {dict(r)["id"]: dict(r) for r in rows}


def search(query: str, *, k: int | None = None, filters: SearchFilters | None = None,
           embedder: Embedder | None = None, reranker: Reranker | None | bool = None
           ) -> list[Hit]:
    """Passages pertinents, les plus pertinents d'abord, SANS seuil appliqué."""
    k = k or config.LAW_TOP_K
    filters = filters or SearchFilters()
    embedder = embedder or get_embedder()
    if reranker is None:
        reranker = get_reranker()
    elif reranker is False:
        reranker = None
    qvec = to_pgvector(embedder.embed_query(query))
    limit = config.LAW_CANDIDATES

    with get_db() as db:
        exact = exact_hits(db, query, filters)
        vec = vector_ranking(db, qvec, embedder.model, filters, limit)
        fts = fulltext_ranking(db, query, filters, limit)
        fused = rrf([vec, fts])
        ordered = sorted(fused, key=lambda i: (-fused[i], i))
        candidate_ids = list(dict.fromkeys(exact + ordered))[:max(limit, len(exact))]
        rows = _details(db, candidate_ids, qvec, embedder.model)

    hits = [Hit(id=i, row=rows[i], similarity=_f(rows[i]["similarity"]), rrf=fused.get(i, 0.0),
                exact=i in exact) for i in candidate_ids if i in rows]

    if reranker is not None and hits:
        to_rerank = [h for h in hits if not h.exact]
        if to_rerank:
            scores = reranker.scores(query, [h.row["breadcrumb"] + "\n" + h.row["text"]
                                             for h in to_rerank])
            for h, s in zip(to_rerank, scores):
                h.rerank_score = s
            to_rerank.sort(key=lambda h: -h.relevance)
        hits = [h for h in hits if h.exact] + to_rerank

    for h in hits:
        if h.row["legal_status"] == "amended":
            h.warnings.append("modifié")
        elif h.row["legal_status"] == "to_verify":
            h.warnings.append("statut juridique à vérifier")
        elif h.row["legal_status"] == "repealed":
            h.warnings.append("abrogé")
        if filters.at_date and h.row["effective_from"] is None:
            h.warnings.append("date d'entrée en vigueur inconnue")
    return hits[:max(k, len([h for h in hits if h.exact]))]


def is_relevant(hit: Hit) -> bool:
    """Seuil minimal : en dessous, le passage ne fonde aucune réponse."""
    if hit.exact:
        return True
    if hit.rerank_score is not None:
        return hit.rerank_score >= config.LAW_MIN_RERANK_SCORE
    return hit.similarity is not None and hit.similarity >= config.LAW_MIN_SIMILARITY


def _f(value) -> float | None:
    return None if value is None else float(value)
