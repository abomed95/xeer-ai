"""Documents privés d'organisation (phase 6) — PostgreSQL uniquement.

Trois verrous indépendants, tous côté serveur :
  1. Row-Level Security (migration 0006) : org_documents, org_files et
     document_chunks ne laissent voir et écrire que les lignes de l'organisation
     posée dans la transaction (`app.current_org`, via `org_scope`). Sans
     contexte, aucune ligne.
  2. Filtre explicite `organization_id = ?` dans CHAQUE requête (y compris la
     recherche vectorielle), avec l'identifiant venant de l'appartenance.
  3. Stockage préfixé `org/<organization_id>/…`, chiffré par une clé propre à
     l'organisation, avec la clé de stockage en donnée associée (crypto.py).

Les originaux ne servent qu'à la consultation et au téléchargement par
l'organisation : jamais à l'entraînement ni à l'affinage d'un modèle.
"""
import hashlib
import json
import logging
import uuid

from app import config
from app.database import IS_POSTGRES, get_db
from app.orgs import crypto

log = logging.getLogger("xeer.orgdocs")

COLLECTION = "org_documents"
CHUNK_TOKENS = 350
EMBED_BATCH = 32


class OrgDocumentError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def available() -> tuple[bool, str]:
    if not IS_POSTGRES:
        return False, "Documents privés : base PostgreSQL requise."
    if not crypto.enabled():
        return False, "Documents privés désactivés : clé de chiffrement non configurée."
    return True, ""


def rls_warning() -> str | None:
    """Avertissement si le rôle PostgreSQL de l'application contourne la RLS."""
    if not IS_POSTGRES:
        return None
    try:
        with get_db() as db:
            row = dict(db.execute("SELECT rolsuper, rolbypassrls FROM pg_roles "
                                  "WHERE rolname = current_user").fetchone())
    except Exception:  # noqa: BLE001
        return "Impossible de vérifier les attributs RLS du rôle de base de données."
    if row["rolsuper"] or row["rolbypassrls"]:
        return ("Le rôle PostgreSQL de l'application est SUPERUSER ou BYPASSRLS : la "
                "Row-Level Security des documents privés est contournée (le filtre "
                "organization_id applicatif reste actif). Utilisez un rôle sans ces attributs.")
    return None


def _require_available() -> None:
    ok, reason = available()
    if not ok:
        raise OrgDocumentError(reason, 503)


def org_scope(db, organization_id: int) -> None:
    """Pose le contexte RLS pour la transaction en cours (SET LOCAL)."""
    if not isinstance(organization_id, int) or organization_id <= 0:
        raise OrgDocumentError("Organisation invalide.", 403)
    db.execute("SELECT set_config('app.current_org', ?, true) AS scope", (str(organization_id),))


def storage_key(organization_id: int, checksum: str, ext: str) -> str:
    return f"org/{int(organization_id)}/{uuid.uuid4().hex}/{checksum}{ext}"


def _chunks(pages: list[tuple[int, str]]) -> list[dict]:
    from app.ingest.law_parser import split_long

    out = []
    for page_number, text in pages:
        text = (text or "").strip()
        if not text:
            continue
        for part in split_long(text, CHUNK_TOKENS):
            if part.strip():
                out.append({"page_number": page_number, "text": part.strip()})
    for i, c in enumerate(out):
        c["chunk_index"] = i
    return out


def _scan(chunks: list[dict]) -> int:
    from app.ingest.pipeline import scan_units
    from app.safety import injection_filter

    return scan_units(chunks, injection_filter.build_detector())


def upload(organization_id: int, *, filename: str, data: bytes, title: str, actor: str,
           embedder=None, allow_ocr: bool = True) -> dict:
    _require_available()
    from app.ingest import formats
    from app.ingest.pipeline import IngestError, check_content
    from app.rag.embeddings import get_embedder, to_pgvector

    try:
        check_content(filename, data, config.LAW_MAX_FILE_MB)
        ext, pages, info = formats.extract(filename, data, allow_ocr=allow_ocr)
    except (IngestError, formats.FormatError, ValueError) as exc:
        raise OrgDocumentError(str(exc)) from exc
    checksum = hashlib.sha256(data).hexdigest()
    chunks = _chunks(pages)
    if not chunks:
        raise OrgDocumentError("Aucun texte exploitable dans ce document.")
    flagged = _scan(chunks)
    embedder = embedder or get_embedder()
    vectors: list[list[float]] = []
    texts = [c["text"] for c in chunks]
    for i in range(0, len(texts), EMBED_BATCH):
        vectors.extend(embedder.embed_documents(texts[i:i + EMBED_BATCH]))

    key = storage_key(organization_id, checksum, ext)
    blob, key_version = crypto.encrypt(organization_id, key, data)
    with get_db() as db:
        org_scope(db, organization_id)
        dup = db.execute("SELECT id FROM org_documents WHERE organization_id = ? AND checksum = ?",
                         (organization_id, checksum)).fetchone()
        if dup:
            raise OrgDocumentError("Ce fichier (même SHA-256) est déjà dans les documents de "
                                   "l'organisation.", 409)
        db.execute("INSERT INTO org_files (organization_id, storage_key, key_version, size, data) "
                   "VALUES (?, ?, ?, ?, ?)", (organization_id, key, key_version, len(blob), blob))
        cur = db.execute(
            "INSERT INTO org_documents (organization_id, title, original_filename, file_format, "
            "checksum, storage_key, size, page_count, chunk_count, flagged_chunks, uploaded_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (organization_id, title.strip(), filename, ext.lstrip("."), checksum, key, len(data),
             info.get("page_count"), len(chunks), flagged, actor))
        doc_id = cur.lastrowid
        for c, vec in zip(chunks, vectors):
            db.execute(
                "INSERT INTO document_chunks (organization_id, document_id, chunk_index, "
                "page_number, text, injection_flags, embedding, embedding_model) "
                "VALUES (?, ?, ?, ?, ?, ?::jsonb, ?::vector, ?)",
                (organization_id, doc_id, c["chunk_index"],
                 c["page_number"] if info.get("has_pages") else None, c["text"],
                 json.dumps(c["injection_flags"]), to_pgvector(vec), embedder.model))
    return get_document(organization_id, doc_id)


_DOC_COLUMNS = ("id, organization_id, title, original_filename, file_format, checksum, size, "
                "status, page_count, chunk_count, flagged_chunks, uploaded_by, created_at")


def _doc(row) -> dict:
    d = dict(row)
    if hasattr(d.get("created_at"), "isoformat"):
        d["created_at"] = d["created_at"].isoformat()
    return d


def list_documents(organization_id: int) -> list[dict]:
    _require_available()
    with get_db() as db:
        org_scope(db, organization_id)
        rows = db.execute(f"SELECT {_DOC_COLUMNS} FROM org_documents WHERE organization_id = ? "
                          "ORDER BY id DESC", (organization_id,)).fetchall()
    return [_doc(r) for r in rows]


def get_document(organization_id: int, doc_id: int) -> dict | None:
    _require_available()
    with get_db() as db:
        org_scope(db, organization_id)
        row = db.execute(f"SELECT {_DOC_COLUMNS} FROM org_documents WHERE id = ? "
                         "AND organization_id = ?", (doc_id, organization_id)).fetchone()
    return _doc(row) if row else None


def download(organization_id: int, doc_id: int) -> tuple[dict, bytes]:
    _require_available()
    with get_db() as db:
        org_scope(db, organization_id)
        row = db.execute(
            "SELECT d.title, d.original_filename, d.file_format, d.storage_key, f.data "
            "FROM org_documents d JOIN org_files f ON f.storage_key = d.storage_key "
            "AND f.organization_id = d.organization_id "
            "WHERE d.id = ? AND d.organization_id = ?", (doc_id, organization_id)).fetchone()
    if row is None:
        raise OrgDocumentError("Document introuvable.", 404)
    r = dict(row)
    if not r["storage_key"].startswith(f"org/{organization_id}/"):
        raise OrgDocumentError("Document introuvable.", 404)
    try:
        data = crypto.decrypt(organization_id, r["storage_key"], bytes(r["data"]))
    except crypto.OrgCryptoError as exc:
        log.error("Déchiffrement refusé", extra={"organization_id": organization_id,
                                                  "document_id": doc_id})
        raise OrgDocumentError("Document illisible.", 500) from exc
    return r, data


def delete(organization_id: int, doc_id: int) -> dict:
    """Supprime un document privé de l'organisation (à sa demande), extraits compris."""
    doc = get_document(organization_id, doc_id)
    if doc is None:
        raise OrgDocumentError("Document introuvable.", 404)
    with get_db() as db:
        org_scope(db, organization_id)
        row = db.execute("SELECT storage_key FROM org_documents WHERE id = ? AND "
                         "organization_id = ?", (doc_id, organization_id)).fetchone()
        key = dict(row)["storage_key"]
        db.execute("DELETE FROM org_documents WHERE id = ? AND organization_id = ?",
                   (doc_id, organization_id))
        db.execute("DELETE FROM org_files WHERE storage_key = ? AND organization_id = ?",
                   (key, organization_id))
    return doc


# --- Recherche ---------------------------------------------------------------
def search(organization_id: int, query: str, *, k: int | None = None, embedder=None,
           reranker=None):
    """Extraits pertinents des documents de CETTE organisation (hybride vecteur + plein texte).

    Les extraits signalés par le filtre anti-injection sont exclus. Renvoie des
    hybrid_search.Hit dont la ligne porte organization_id, pour revérification.
    """
    _require_available()
    from app.rag import hybrid_search
    from app.rag.embeddings import get_embedder, to_pgvector
    from app.rag.reranker import get_reranker

    k = k or config.ORG_DOCS_TOP_K
    embedder = embedder or get_embedder()
    if reranker is None:
        reranker = get_reranker()
    elif reranker is False:
        reranker = None
    qvec = to_pgvector(embedder.embed_query(query))
    limit = config.LAW_CANDIDATES
    base = ("c.organization_id = ? AND d.organization_id = ? "
            "AND c.injection_flags = '[]'::jsonb")
    with get_db() as db:
        org_scope(db, organization_id)
        vec = [dict(r)["id"] for r in db.execute(
            "SELECT c.id FROM document_chunks c JOIN org_documents d ON d.id = c.document_id "
            f"WHERE {base} AND c.embedding IS NOT NULL AND c.embedding_model = ? "
            "ORDER BY c.embedding <=> ?::vector LIMIT ?",
            (organization_id, organization_id, embedder.model, qvec, limit)).fetchall()]
        fts = [dict(r)["id"] for r in db.execute(
            "SELECT c.id FROM document_chunks c JOIN org_documents d ON d.id = c.document_id, "
            "to_tsquery('french', replace(plainto_tsquery('french', ?)::text, ' & ', ' | ')) q "
            f"WHERE {base} AND c.tsv @@ q ORDER BY ts_rank_cd(c.tsv, q) DESC, c.id LIMIT ?",
            (query, organization_id, organization_id, limit)).fetchall()]
        fused = hybrid_search.rrf([vec, fts])
        ids = sorted(fused, key=lambda i: (-fused[i], i))[:limit]
        rows = {}
        if ids:
            marks = ", ".join("?" for _ in ids)
            for r in db.execute(
                    "SELECT c.id, c.organization_id, c.document_id, c.chunk_index, c.page_number, "
                    "c.text, d.title AS document_title, d.chunk_count, "
                    "CASE WHEN c.embedding_model = ? THEN 1 - (c.embedding <=> ?::vector) "
                    "END AS similarity FROM document_chunks c "
                    "JOIN org_documents d ON d.id = c.document_id "
                    f"WHERE c.id IN ({marks}) AND {base}",
                    [embedder.model, qvec, *ids, organization_id, organization_id]).fetchall():
                rows[dict(r)["id"]] = dict(r)
    hits = [hybrid_search.Hit(id=i, row=rows[i], similarity=hybrid_search._f(rows[i]["similarity"]),
                              rrf=fused[i]) for i in ids if i in rows]
    if reranker is not None and hits:
        scores = reranker.scores(query, [h.row["text"] for h in hits])
        for h, s in zip(hits, scores):
            h.rerank_score = s
        hits.sort(key=lambda h: -h.relevance)
    # Revérification : une ligne d'une autre organisation ne passe jamais.
    hits = [h for h in hits if h.row["organization_id"] == organization_id]
    return [h for h in hits if hybrid_search.is_relevant(h)][:k]
