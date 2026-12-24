"""Écritures dans le corpus djibouti_law (PostgreSQL) et cycle de validation.

Cycle d'une version de document (et de ses articles) :

    pending_review ──validate──▶ validated ──publish──▶ published ──archive──▶ archived
          │                          │
          └────────reject────────────┴──▶ rejected

Seuls les articles `published` sont interrogeables. Publier une version
archive la version publiée précédente du même document. Chaque action est
tracée dans document_validations (qui, quand, quoi). Le statut JURIDIQUE
(in_force, amended, repealed, to_verify) est distinct et ne change que par une
décision explicite (set_legal_status), jamais par déduction automatique.
"""
import json
from dataclasses import dataclass

from app import database
from app.database import get_db

VALIDATION_STATUSES = ("draft", "pending_review", "validated", "published", "rejected", "archived")
LEGAL_STATUSES = ("in_force", "amended", "repealed", "to_verify")
TRANSITIONS = {
    "validate": ({"pending_review"}, "validated"),
    "publish": ({"validated"}, "published"),
    "reject": ({"pending_review", "validated"}, "rejected"),
    "archive": ({"published", "validated", "rejected"}, "archived"),
}


class LawStoreError(Exception):
    pass


def require_postgres() -> None:
    if not database.IS_POSTGRES:
        raise LawStoreError("Le corpus djibouti_law exige PostgreSQL (DATABASE_URL) avec pgvector.")


# Rôles habilités à la Bibliothèque juridique. Le rôle historique « admin »
# (seul rôle d'administration existant avant la phase 4) vaut super_admin : il
# n'est jamais renommé, pour ne réécrire aucun compte.
# Rôles globaux : définis dans le module unique de permissions (phase 6).
from app.permissions import GLOBAL_LIBRARY_ROLES_ORDERED as LIBRARY_ROLES  # noqa: E402
from app.permissions import SUPER_ADMIN_ROLES_ORDERED as SUPER_ADMIN_ROLES  # noqa: E402


def require_library_role(actor: str) -> dict:
    """L'auteur d'une action doit être un compte existant admin / super_admin / legal_editor."""
    with get_db() as db:
        row = db.execute("SELECT id, email, role FROM users WHERE lower(email) = lower(?)",
                         (actor.strip(),)).fetchone()
    if row is None or dict(row)["role"] not in LIBRARY_ROLES:
        raise LawStoreError(f"« {actor} » n'a pas de rôle habilité "
                            f"({', '.join(LIBRARY_ROLES)}).")
    return dict(row)


require_admin = require_library_role   # nom de la phase 3


def find_version_by_checksum(checksum: str) -> dict | None:
    with get_db() as db:
        row = db.execute(
            "SELECT v.id, v.validation_status, d.document_id FROM legal_document_versions v "
            "JOIN legal_documents d ON d.id = v.document_id WHERE v.checksum = ?",
            (checksum,)).fetchone()
    return dict(row) if row else None


@dataclass
class DocumentMeta:
    document_id: str
    title: str
    document_type: str
    domain: str | None = None
    category: str | None = None
    official_reference: str | None = None
    issuing_authority: str | None = None
    publication_date: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None
    language: str = "fr"
    source_url: str | None = None

    def __post_init__(self):
        # Vocabulaire fermé des domaines (phase 9) : vérifié dès la saisie
        # (CLI, dépôt dans la bibliothèque), avant toute mise en file.
        self.domain = _vocabulary_domain(self.domain)


def _log(db, *, document_pk: int, version_id: int | None, action: str, actor: str,
         from_status: str | None = None, to_status: str | None = None,
         details: dict | None = None, article_id: int | None = None) -> None:
    db.execute(
        "INSERT INTO document_validations (document_id, version_id, article_id, action, actor, "
        "from_status, to_status, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb)",
        (document_pk, version_id, article_id, action, actor, from_status, to_status,
         json.dumps(details or {}, ensure_ascii=False)))


def store_ingestion(*, meta: DocumentMeta, version_label: str | None, source_file: str,
                    original_filename: str, checksum: str, file_size: int, page_count: int,
                    language: str | None, report: dict, articles: list[dict],
                    embedding_model: str, actor: str, file_format: str | None = None) -> dict:
    """Enregistre une version et ses articles, en pending_review, en UNE transaction.

    Un document existant (même document_id) garde ses métadonnées : la
    nouvelle version s'y rattache, rien n'est écrasé.
    """
    require_postgres()
    with get_db() as db:
        row = db.execute("SELECT id FROM legal_documents WHERE document_id = ?",
                         (meta.document_id,)).fetchone()
        created_document = row is None
        if created_document:
            document_pk = db.execute(
                "INSERT INTO legal_documents (document_id, title, domain, category, document_type, "
                "official_reference, issuing_authority, publication_date, effective_from, "
                "effective_to, language, source_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (meta.document_id, meta.title, meta.domain, meta.category, meta.document_type,
                 meta.official_reference, meta.issuing_authority, meta.publication_date,
                 meta.effective_from, meta.effective_to, meta.language, meta.source_url),
            ).lastrowid
        else:
            document_pk = dict(row)["id"]

        version_id = db.execute(
            "INSERT INTO legal_document_versions (document_id, version_label, source_file, "
            "original_filename, checksum, file_size, page_count, language, publication_date, "
            "effective_from, effective_to, validation_status, ingestion_report, embedding_model, "
            "created_by, file_format) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', "
            "?::jsonb, ?, ?, ?)",
            (document_pk, version_label, source_file, original_filename, checksum, file_size,
             page_count, language, meta.publication_date, meta.effective_from, meta.effective_to,
             json.dumps(report, ensure_ascii=False), embedding_model, actor, file_format),
        ).lastrowid

        for a in articles:
            db.execute(
                "INSERT INTO legal_articles (version_id, document_id, position, article_number, "
                "article_label, chunk_index, chunk_count, book, title_heading, chapter, section, "
                "breadcrumb, text, indexed_text, page_number, page_end, amendment_references, "
                "validation_status, effective_from, effective_to, checksum, embedding, "
                "embedding_model, injection_flags) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?::jsonb, 'pending_review', ?, ?, ?, ?::vector, ?, ?::jsonb)",
                (version_id, document_pk, a["position"], a["article_number"], a["article_label"],
                 a["chunk_index"], a["chunk_count"], a["book"], a["title_heading"], a["chapter"],
                 a["section"], a["breadcrumb"], a["text"], a["indexed_text"], a["page_number"],
                 a["page_end"], json.dumps(a["amendment_references"], ensure_ascii=False),
                 meta.effective_from, meta.effective_to, a["checksum"], a["embedding"],
                 embedding_model,
                 json.dumps(a.get("injection_flags") or [], ensure_ascii=False)))

        _log(db, document_pk=document_pk, version_id=version_id, action="ingest", actor=actor,
             to_status="pending_review",
             details={"checksum": checksum, "units": len(articles),
                      "created_document": created_document, "original_filename": original_filename,
                      "injection_flagged_units": sum(1 for a in articles
                                                     if a.get("injection_flags"))})
    return {"document_pk": document_pk, "version_id": version_id,
            "created_document": created_document, "units": len(articles)}


def _version(db, version_id: int) -> dict:
    row = db.execute(
        "SELECT v.id, v.document_id AS document_pk, v.validation_status, d.document_id, d.title "
        "FROM legal_document_versions v JOIN legal_documents d ON d.id = v.document_id "
        "WHERE v.id = ? FOR UPDATE OF v", (version_id,)).fetchone()
    if row is None:
        raise LawStoreError(f"Version {version_id} introuvable.")
    return dict(row)


def transition(version_id: int, action: str, actor: str, reason: str | None = None) -> dict:
    """validate | publish | reject | archive, sur une version et tous ses articles."""
    require_postgres()
    if action not in TRANSITIONS:
        raise LawStoreError(f"Action inconnue : {action}")
    allowed_from, to_status = TRANSITIONS[action]
    with get_db() as db:
        v = _version(db, version_id)
        if v["validation_status"] not in allowed_from:
            raise LawStoreError(
                f"Impossible de « {action} » la version {version_id} : statut "
                f"« {v['validation_status']} » (attendu : {sorted(allowed_from)}).")
        archived: list[int] = []
        if action in ("validate", "publish"):
            pending = db.execute(
                "SELECT count(*) AS n FROM legal_articles WHERE version_id = ? "
                "AND jsonb_array_length(injection_flags) > 0 AND injection_reviewed_at IS NULL",
                (version_id,)).fetchone()["n"]
            if pending:
                raise LawStoreError(
                    f"{pending} passage(s) signalé(s) par le filtre anti-injection n'ont pas été "
                    "examinés : les examiner (corriger ou confirmer) avant de valider ou publier.")
        if action == "publish":
            rows = db.execute(
                "SELECT id FROM legal_document_versions WHERE document_id = ? AND id <> ? "
                "AND validation_status = 'published'", (v["document_pk"], version_id)).fetchall()
            for r in rows:
                old = dict(r)["id"]
                db.execute("UPDATE legal_document_versions SET validation_status = 'archived' "
                           "WHERE id = ?", (old,))
                db.execute("UPDATE legal_articles SET validation_status = 'archived', "
                           "updated_at = now() WHERE version_id = ?", (old,))
                _log(db, document_pk=v["document_pk"], version_id=old, action="archive",
                     actor=actor, from_status="published", to_status="archived",
                     details={"reason": f"remplacée par la version {version_id}"})
                archived.append(old)
        stamp = action in ("validate", "publish")
        db.execute(
            "UPDATE legal_document_versions SET validation_status = ?"
            + (", validated_by = ?, validation_date = now()" if stamp else "") + " WHERE id = ?",
            (to_status, actor, version_id) if stamp else (to_status, version_id))
        db.execute(
            "UPDATE legal_articles SET validation_status = ?, updated_at = now()"
            + (", validated_by = ?, validation_date = now()" if stamp else "")
            + " WHERE version_id = ?",
            (to_status, actor, version_id) if stamp else (to_status, version_id))
        _log(db, document_pk=v["document_pk"], version_id=version_id, action=action, actor=actor,
             from_status=v["validation_status"], to_status=to_status,
             details={"reason": reason} if reason else {})
        if action == "publish":
            # Veille réglementaire (phase 10) : alertes des articles suivis, même
            # transaction, sous point de sauvegarde (jamais bloquant).
            from app.services import watch

            watch.on_publish(db, v["document_pk"], version_id, archived)
    return {"version_id": version_id, "from": v["validation_status"], "to": to_status,
            "archived_versions": archived}


def set_legal_status(version_id: int, legal_status: str, actor: str, reason: str,
                     article_numbers: list[str] | None = None) -> int:
    """Statut juridique documenté (raison obligatoire), pour la version ou des articles."""
    require_postgres()
    if legal_status not in LEGAL_STATUSES:
        raise LawStoreError(f"Statut juridique inconnu : {legal_status}")
    if not reason.strip():
        raise LawStoreError("Une justification (référence du texte modificatif…) est obligatoire.")
    with get_db() as db:
        v = _version(db, version_id)
        sql = "UPDATE legal_articles SET legal_status = ?, updated_at = now() WHERE version_id = ?"
        params: tuple = (legal_status, version_id)
        if article_numbers:
            sql += " AND article_number = ANY(?)"
            params += (list(article_numbers),)
        count = db.execute(sql, params).rowcount
        if not article_numbers:
            db.execute("UPDATE legal_documents SET legal_status = ?, updated_at = now() WHERE id = ?",
                       (legal_status, v["document_pk"]))
        _log(db, document_pk=v["document_pk"], version_id=version_id, action="set_status",
             actor=actor, to_status=legal_status,
             details={"reason": reason, "articles": article_numbers or "all"})
        from datetime import datetime, timezone

        from app.services import watch

        watch.on_status(db, version_id, legal_status, reason.strip(), article_numbers or None,
                        datetime.now(timezone.utc).isoformat())
    return count


def version_summary(version_id: int) -> dict:
    require_postgres()
    with get_db() as db:
        row = db.execute(
            "SELECT v.id, v.version_label, v.validation_status, v.checksum, v.page_count, "
            "v.ingestion_report, v.embedding_model, v.created_by, v.created_at, "
            "d.document_id, d.title FROM legal_document_versions v "
            "JOIN legal_documents d ON d.id = v.document_id WHERE v.id = ?",
            (version_id,)).fetchone()
        if row is None:
            raise LawStoreError(f"Version {version_id} introuvable.")
        counts = db.execute(
            "SELECT validation_status, legal_status, count(*) AS n FROM legal_articles "
            "WHERE version_id = ? GROUP BY validation_status, legal_status", (version_id,)).fetchall()
        history = db.execute(
            "SELECT action, actor, from_status, to_status, details, created_at "
            "FROM document_validations WHERE version_id = ? ORDER BY id", (version_id,)).fetchall()
    out = {k: (str(v) if k == "created_at" else v) for k, v in dict(row).items()}
    out["article_counts"] = [dict(c) for c in counts]
    out["history"] = [{**dict(h), "created_at": str(dict(h)["created_at"])} for h in history]
    return out


def list_versions() -> list[dict]:
    require_postgres()
    with get_db() as db:
        rows = db.execute(
            "SELECT d.document_id, d.title, d.document_type, d.legal_status, v.id AS version_id, "
            "v.version_label, v.validation_status, v.created_at, "
            "(SELECT count(*) FROM legal_articles a WHERE a.version_id = v.id) AS units "
            "FROM legal_documents d JOIN legal_document_versions v ON v.document_id = d.id "
            "ORDER BY d.document_id, v.id").fetchall()
    return [{**dict(r), "created_at": str(dict(r)["created_at"])} for r in rows]


# --------------------------------------------------------------------------
# Phase 4 : Bibliothèque juridique (écran de validation)
# --------------------------------------------------------------------------
ARTICLE_EDITABLE = ("text", "article_number", "article_label", "page_number", "page_end",
                    "book", "title_heading", "chapter", "section")
DOCUMENT_EDITABLE = ("title", "domain", "category", "document_type", "official_reference",
                     "issuing_authority", "publication_date", "effective_from", "effective_to",
                     "source_url")
DATE_FIELDS = ("publication_date", "effective_from", "effective_to")


def _vocabulary_domain(value: str | None) -> str | None:
    from app import workspaces

    try:
        return workspaces.canonical_domain(value)
    except workspaces.WorkspaceError as exc:
        raise LawStoreError(str(exc)) from exc


def _jsonable(value):
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)


def _row(row) -> dict:
    return {k: _jsonable(v) for k, v in dict(row).items()}


def _breadcrumb(title: str, unit: dict) -> str:
    label = unit.get("article_label") or ""
    if (unit.get("chunk_count") or 1) > 1:
        label = f"{label} (partie {unit['chunk_index'] + 1}/{unit['chunk_count']})"
    parts = [title, unit.get("book"), unit.get("title_heading"), unit.get("chapter"),
             unit.get("section"), label]
    return " > ".join(p for p in parts if p)


def _reindex_units(db, units: list[dict], title: str, embedder, detector) -> None:
    """Recalcule fil d'Ariane, texte indexé, embedding et signalements d'unités modifiées."""
    from app.rag.embeddings import to_pgvector

    for u in units:
        u["breadcrumb"] = _breadcrumb(title, u)
        u["indexed_text"] = f"{u['breadcrumb']}\n{u['text']}"
    vectors = embedder.embed_documents([u["indexed_text"] for u in units])
    flags = (detector.scan_many([u["text"] for u in units]) if detector
             else [[] for _ in units])
    for u, vec, found in zip(units, vectors, flags):
        db.execute(
            "UPDATE legal_articles SET breadcrumb = ?, indexed_text = ?, embedding = ?::vector, "
            "embedding_model = ?, injection_flags = ?::jsonb, injection_reviewed_by = NULL, "
            "injection_reviewed_at = NULL, updated_at = now() WHERE id = ?",
            (u["breadcrumb"], u["indexed_text"], to_pgvector(vec), embedder.model,
             json.dumps([f.to_dict() for f in found], ensure_ascii=False), u["id"]))


def _article_for_update(db, article_id: int) -> dict:
    row = db.execute(
        "SELECT a.*, v.validation_status AS version_status, d.title AS document_title "
        "FROM legal_articles a JOIN legal_document_versions v ON v.id = a.version_id "
        "JOIN legal_documents d ON d.id = a.document_id WHERE a.id = ? FOR UPDATE OF a",
        (article_id,)).fetchone()
    if row is None:
        raise LawStoreError(f"Article {article_id} introuvable.")
    return dict(row)


def correct_article(article_id: int, changes: dict, actor: str, *, embedder=None,
                    detector="default") -> dict:
    """Corrige une unité (OCR, découpage) tant que sa version est en pending_review.

    Le texte indexé, l'embedding et les signalements anti-injection sont
    recalculés ; l'avant / après est journalisé (action « correct »).
    """
    from app.rag.embeddings import get_embedder
    from app.safety import injection_filter

    require_postgres()
    unknown = set(changes) - set(ARTICLE_EDITABLE)
    if unknown:
        raise LawStoreError(f"Champs non modifiables : {sorted(unknown)}")
    if "text" in changes and not str(changes["text"] or "").strip():
        raise LawStoreError("Le texte d'un article ne peut pas être vide.")
    for key in ("page_number", "page_end"):
        if key not in changes:
            continue
        if changes[key] in ("", None):
            changes[key] = None
        else:
            try:
                changes[key] = int(changes[key])
            except (TypeError, ValueError) as exc:
                raise LawStoreError(f"{key} : nombre entier attendu.") from exc
    if detector == "default":
        detector = injection_filter.build_detector()
    embedder = embedder or get_embedder()
    with get_db() as db:
        a = _article_for_update(db, article_id)
        if a["version_status"] != "pending_review":
            raise LawStoreError("Correction possible seulement sur une version en attente de "
                                f"validation (statut actuel : {a['version_status']}).")
        before = {k: a[k] for k in changes if a[k] != changes[k]}
        if not before:
            return {"article_id": article_id, "changed": []}
        after = {k: changes[k] for k in before}
        sets = ", ".join(f"{k} = ?" for k in after)
        params = list(after.values())
        if "text" in after:
            import hashlib

            sets += ", checksum = ?"
            params.append(hashlib.sha256(after["text"].encode("utf-8")).hexdigest())
        db.execute(f"UPDATE legal_articles SET {sets}, updated_at = now() WHERE id = ?",
                   (*params, article_id))
        unit = {**a, **after}
        _reindex_units(db, [unit], a["document_title"], embedder, detector)
        _log(db, document_pk=a["document_id"], version_id=a["version_id"], article_id=article_id,
             action="correct", actor=actor,
             details={"before": {k: _jsonable(v) for k, v in before.items()},
                      "after": {k: _jsonable(v) for k, v in after.items()}})
    return {"article_id": article_id, "changed": sorted(after)}


def review_flags(article_id: int, actor: str, note: str) -> dict:
    """Le validateur confirme avoir examiné les signalements anti-injection d'une unité."""
    require_postgres()
    if not (note or "").strip():
        raise LawStoreError("Indiquer la conclusion de l'examen (faux positif, texte corrigé…).")
    with get_db() as db:
        a = _article_for_update(db, article_id)
        if not a["injection_flags"]:
            raise LawStoreError("Cette unité n'a aucun signalement.")
        db.execute("UPDATE legal_articles SET injection_reviewed_by = ?, "
                   "injection_reviewed_at = now() WHERE id = ?", (actor, article_id))
        _log(db, document_pk=a["document_id"], version_id=a["version_id"], article_id=article_id,
             action="review_flag", actor=actor,
             details={"note": note.strip(), "flags": a["injection_flags"]})
    return {"article_id": article_id, "reviewed_by": actor}


def update_document_meta(document_pk: int, changes: dict, actor: str, *, embedder=None,
                         version_id: int | None = None) -> dict:
    """Métadonnées du document (avant / après journalisés, action « edit_meta »).

    Les dates inconnues restent vides : jamais devinées. Un changement de titre
    recalcule le fil d'Ariane et l'embedding des unités du document.
    """
    from app.ingest.pipeline import DOCUMENT_TYPES, iso_date, IngestError
    from app.rag.embeddings import get_embedder

    require_postgres()
    version_label = changes.pop("version_label", None) if "version_label" in changes else ...
    unknown = set(changes) - set(DOCUMENT_EDITABLE)
    if unknown:
        raise LawStoreError(f"Champs non modifiables : {sorted(unknown)}")
    clean = {}
    for k, v in changes.items():
        v = v.strip() if isinstance(v, str) else v
        v = None if v == "" else v
        if k in DATE_FIELDS:
            try:
                v = iso_date(v)
            except IngestError as exc:
                raise LawStoreError(str(exc)) from exc
        clean[k] = v
    if "title" in clean and not clean["title"]:
        raise LawStoreError("Titre obligatoire.")
    if "document_type" in clean and clean["document_type"] not in DOCUMENT_TYPES:
        raise LawStoreError(f"document_type inconnu (attendu : {', '.join(DOCUMENT_TYPES)}).")
    blob = f"{clean.get('title', '')} {clean.get('official_reference', '')}".lower()
    if "ohada" in blob:
        raise LawStoreError("Djibouti n'est pas membre de l'OHADA : texte exclu du corpus.")
    with get_db() as db:
        row = db.execute("SELECT * FROM legal_documents WHERE id = ? FOR UPDATE",
                         (document_pk,)).fetchone()
        if row is None:
            raise LawStoreError(f"Document {document_pk} introuvable.")
        current = dict(row)
        if clean.get("domain") is not None and clean["domain"] != current["domain"]:
            # Nouvelle valeur : vocabulaire fermé. Une valeur ancienne renvoyée
            # telle quelle par le formulaire n'est ni refusée ni réécrite.
            clean["domain"] = _vocabulary_domain(clean["domain"])
        before = {k: _jsonable(current[k]) for k in clean if _jsonable(current[k]) != clean[k]}
        after = {k: clean[k] for k in before}
        if version_label is not ... and version_id:
            old = db.execute("SELECT version_label FROM legal_document_versions WHERE id = ? "
                             "AND document_id = ?", (version_id, document_pk)).fetchone()
            if old is None:
                raise LawStoreError("Version étrangère à ce document.")
            new_label = (version_label or "").strip() or None
            if dict(old)["version_label"] != new_label:
                db.execute("UPDATE legal_document_versions SET version_label = ? WHERE id = ?",
                           (new_label, version_id))
                before["version_label"] = dict(old)["version_label"]
                after["version_label"] = new_label
        doc_changes = {k: v for k, v in after.items() if k != "version_label"}
        if doc_changes:
            sets = ", ".join(f"{k} = ?" for k in doc_changes)
            db.execute(f"UPDATE legal_documents SET {sets}, updated_at = now() WHERE id = ?",
                       (*doc_changes.values(), document_pk))
        if "title" in doc_changes:
            units = [dict(r) for r in db.execute(
                "SELECT id, text, article_label, chunk_index, chunk_count, book, title_heading, "
                "chapter, section FROM legal_articles WHERE document_id = ? ORDER BY id",
                (document_pk,)).fetchall()]
            if units:
                # Le texte ne change pas : les signalements existants restent valables,
                # on ne recalcule donc que fil d'Ariane et embedding.
                _reembed(db, units, doc_changes["title"], embedder or get_embedder())
        if after:
            _log(db, document_pk=document_pk, version_id=version_id, action="edit_meta",
                 actor=actor, details={"before": before, "after": after})
    return {"document_pk": document_pk, "changed": sorted(after)}


def _reembed(db, units: list[dict], title: str, embedder) -> None:
    from app.rag.embeddings import to_pgvector

    for u in units:
        u["breadcrumb"] = _breadcrumb(title, u)
        u["indexed_text"] = f"{u['breadcrumb']}\n{u['text']}"
    vectors = embedder.embed_documents([u["indexed_text"] for u in units])
    for u, vec in zip(units, vectors):
        db.execute("UPDATE legal_articles SET breadcrumb = ?, indexed_text = ?, "
                   "embedding = ?::vector, embedding_model = ?, updated_at = now() WHERE id = ?",
                   (u["breadcrumb"], u["indexed_text"], to_pgvector(vec), embedder.model, u["id"]))


def record_amendment(*, target_article_id: int, amending_document_id: str, effect: str,
                     note: str, actor: str, amending_article_number: str | None = None,
                     effective_date: str | None = None) -> dict:
    """Un acte du corpus modifie ou abroge un article : lien + statut juridique.

    L'acte modificatif doit être un document du corpus (déposé, même non publié).
    Toutes les parties de l'article (alinéas découpés) reçoivent le statut. Rien
    n'est déduit automatiquement : c'est une décision explicite, justifiée et
    journalisée (action « amend »).
    """
    from app.ingest.pipeline import IngestError, iso_date

    require_postgres()
    if effect not in ("amended", "repealed"):
        raise LawStoreError("Effet attendu : amended ou repealed.")
    if not (note or "").strip():
        raise LawStoreError("Justification obligatoire (référence de la disposition modificative).")
    try:
        effective_date = iso_date(effective_date)
    except IngestError as exc:
        raise LawStoreError(str(exc)) from exc
    with get_db() as db:
        target = _article_for_update(db, target_article_id)
        src = db.execute("SELECT id, title FROM legal_documents WHERE document_id = ?",
                         ((amending_document_id or "").strip(),)).fetchone()
        if src is None:
            raise LawStoreError(f"Acte modificatif « {amending_document_id} » absent du corpus : "
                                "le déposer d'abord.")
        src = dict(src)
        if src["id"] == target["document_id"]:
            raise LawStoreError("Un texte ne peut pas se modifier lui-même ici.")
        if target["article_number"]:
            units = [dict(r) for r in db.execute(
                "SELECT id, legal_status FROM legal_articles WHERE version_id = ? "
                "AND article_number = ?", (target["version_id"], target["article_number"])
            ).fetchall()]
        else:
            units = [{"id": target["id"], "legal_status": target["legal_status"]}]
        ids = []
        for u in units:
            amendment_id = db.execute(
                "INSERT INTO legal_amendments (target_article_id, target_version_id, "
                "amending_document_id, amending_article_number, effect, effective_date, note, "
                "previous_legal_status, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (u["id"], target["version_id"], src["id"],
                 (amending_article_number or "").strip() or None, effect, effective_date,
                 note.strip(), u["legal_status"], actor)).lastrowid
            ids.append(amendment_id)
            db.execute("UPDATE legal_articles SET legal_status = ?, updated_at = now() "
                       "WHERE id = ?", (effect, u["id"]))
        _log(db, document_pk=target["document_id"], version_id=target["version_id"],
             article_id=target_article_id, action="amend", actor=actor,
             from_status=target["legal_status"], to_status=effect,
             details={"amending_document": amending_document_id,
                      "amending_title": src["title"],
                      "amending_article": amending_article_number, "units": [u["id"] for u in units],
                      "effective_date": effective_date, "note": note.strip()})
        from app.services import watch

        watch.on_amendment(db, ids)
    return {"amendment_ids": ids, "units": len(units), "effect": effect}


def counters() -> dict:
    """Compteurs RÉELS, calculés à chaque appel à partir des tables (jamais simulés).

    - imported      : versions enregistrées (tous statuts) ;
    - pending       : versions en attente de validation (pending_review) ;
    - in_progress   : imports en file ou en cours ;
    - validated / published / rejected / archived : versions par statut ;
    - ocr_errors    : imports échoués à l'extraction + versions dont des pages
                      sont restées sans texte après OCR ;
    - duplicates    : dépôts refusés car déjà présents (même SHA-256) ;
    - failed        : imports échoués (toutes étapes) ;
    - flagged_units : unités signalées par le filtre anti-injection non examinées ;
    - last_update   : date de la dernière action (journal, imports).
    """
    require_postgres()
    with get_db() as db:
        by_status = {dict(r)["validation_status"]: dict(r)["n"] for r in db.execute(
            "SELECT validation_status, count(*) AS n FROM legal_document_versions "
            "GROUP BY validation_status").fetchall()}
        jobs = {dict(r)["status"]: dict(r)["n"] for r in db.execute(
            "SELECT status, count(*) AS n FROM legal_ingestion_jobs GROUP BY status").fetchall()}
        extraction_failures = db.execute(
            "SELECT count(*) AS n FROM legal_ingestion_jobs WHERE status = 'failed' "
            "AND error_stage = 'extraction'").fetchone()["n"]
        pages_without_text = db.execute(
            "SELECT count(*) AS n FROM legal_document_versions WHERE file_format IS DISTINCT FROM "
            "'txt' AND jsonb_array_length(COALESCE(ingestion_report->'pages_without_text_layer', "
            "'[]'::jsonb)) > 0").fetchone()["n"]
        flagged = db.execute(
            "SELECT count(*) AS n FROM legal_articles WHERE jsonb_array_length(injection_flags) > 0 "
            "AND injection_reviewed_at IS NULL").fetchone()["n"]
        last = db.execute(
            "SELECT GREATEST((SELECT max(created_at) FROM document_validations), "
            "(SELECT max(COALESCE(finished_at, created_at)) FROM legal_ingestion_jobs)) AS t"
        ).fetchone()["t"]
        published_units = db.execute(
            "SELECT count(*) AS n FROM legal_articles WHERE validation_status = 'published' "
            "AND organization_id IS NULL").fetchone()["n"]
    return {
        "imported": sum(by_status.values()),
        "pending": by_status.get("pending_review", 0),
        "in_progress": jobs.get("queued", 0) + jobs.get("running", 0),
        "validated": by_status.get("validated", 0),
        "published": by_status.get("published", 0),
        "rejected": by_status.get("rejected", 0),
        "archived": by_status.get("archived", 0),
        "published_units": published_units,
        "ocr_errors": extraction_failures + pages_without_text,
        "duplicates": jobs.get("duplicate", 0),
        "failed": jobs.get("failed", 0),
        "flagged_units": flagged,
        "last_update": _jsonable(last),
    }


def list_documents(*, status: str | None = None, domain: str | None = None) -> list[dict]:
    """Une ligne par version, filtrable par statut de validation et domaine."""
    require_postgres()
    sql = ("SELECT d.id AS document_pk, d.document_id, d.title, d.domain, d.document_type, "
           "d.legal_status, v.id AS version_id, v.version_label, v.validation_status, "
           "v.file_format, v.original_filename, v.created_by, v.created_at, "
           "(SELECT count(*) FROM legal_articles a WHERE a.version_id = v.id) AS units, "
           "(SELECT count(*) FROM legal_articles a WHERE a.version_id = v.id "
           " AND jsonb_array_length(a.injection_flags) > 0 AND a.injection_reviewed_at IS NULL) "
           "AS flagged_units "
           "FROM legal_documents d JOIN legal_document_versions v ON v.document_id = d.id "
           "WHERE d.organization_id IS NULL")
    params: list = []
    if status:
        if status not in VALIDATION_STATUSES:
            raise LawStoreError(f"Statut inconnu : {status}")
        sql += " AND v.validation_status = ?"
        params.append(status)
    if domain:
        sql += " AND lower(d.domain) = lower(?)"
        params.append(domain)
    sql += " ORDER BY v.created_at DESC, v.id DESC"
    with get_db() as db:
        return [_row(r) for r in db.execute(sql, tuple(params)).fetchall()]


def list_domains() -> list[str]:
    require_postgres()
    with get_db() as db:
        return [dict(r)["domain"] for r in db.execute(
            "SELECT DISTINCT domain FROM legal_documents WHERE domain IS NOT NULL "
            "AND organization_id IS NULL ORDER BY domain").fetchall()]


def version_detail(version_id: int) -> dict:
    """Tout ce que l'écran de validation affiche : document, version, unités, historique."""
    require_postgres()
    with get_db() as db:
        row = db.execute(
            "SELECT v.id AS version_id, v.version_label, v.validation_status, v.checksum, "
            "v.page_count, v.file_format, v.original_filename, v.source_file, v.language, "
            "v.ingestion_report, v.embedding_model, v.created_by, v.created_at, v.validated_by, "
            "v.validation_date, d.id AS document_pk, d.document_id, d.title, d.domain, "
            "d.category, d.document_type, d.official_reference, d.issuing_authority, "
            "d.publication_date, d.effective_from, d.effective_to, d.legal_status, d.source_url "
            "FROM legal_document_versions v JOIN legal_documents d ON d.id = v.document_id "
            "WHERE v.id = ? AND d.organization_id IS NULL", (version_id,)).fetchone()
        if row is None:
            raise LawStoreError(f"Version {version_id} introuvable.")
        articles = db.execute(
            "SELECT a.id, a.position, a.article_number, a.article_label, a.chunk_index, "
            "a.chunk_count, a.book, a.title_heading, a.chapter, a.section, a.breadcrumb, a.text, "
            "a.page_number, a.page_end, a.legal_status, a.validation_status, "
            "a.amendment_references, a.injection_flags, a.injection_reviewed_by, "
            "a.injection_reviewed_at, "
            "(SELECT COALESCE(json_agg(json_build_object('effect', m.effect, "
            "  'document_id', md.document_id, 'title', md.title, "
            "  'article', m.amending_article_number, 'effective_date', m.effective_date, "
            "  'note', m.note, 'created_by', m.created_by) ORDER BY m.id), '[]'::json) "
            " FROM legal_amendments m JOIN legal_documents md ON md.id = m.amending_document_id "
            " WHERE m.target_article_id = a.id) AS amended_by "
            "FROM legal_articles a WHERE a.version_id = ? ORDER BY a.position, a.chunk_index",
            (version_id,)).fetchall()
        history = db.execute(
            "SELECT id, action, actor, article_id, from_status, to_status, details, created_at "
            "FROM document_validations WHERE version_id = ? "
            "OR (version_id IS NULL AND document_id = ?) ORDER BY id DESC",
            (version_id, dict(row)["document_pk"])).fetchall()
    out = _row(row)
    out["articles"] = [_row(a) for a in articles]
    out["history"] = [_row(h) for h in history]
    return out
