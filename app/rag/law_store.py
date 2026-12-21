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


def require_admin(actor: str) -> dict:
    """L'auteur d'une action doit être un compte administrateur existant."""
    with get_db() as db:
        row = db.execute("SELECT id, email, role FROM users WHERE lower(email) = lower(?)",
                         (actor.strip(),)).fetchone()
    if row is None or dict(row)["role"] != "admin":
        raise LawStoreError(f"« {actor} » n'est pas un compte administrateur.")
    return dict(row)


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
                    embedding_model: str, actor: str) -> dict:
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
            "created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?::jsonb, ?, ?)",
            (document_pk, version_label, source_file, original_filename, checksum, file_size,
             page_count, language, meta.publication_date, meta.effective_from, meta.effective_to,
             json.dumps(report, ensure_ascii=False), embedding_model, actor),
        ).lastrowid

        for a in articles:
            db.execute(
                "INSERT INTO legal_articles (version_id, document_id, position, article_number, "
                "article_label, chunk_index, chunk_count, book, title_heading, chapter, section, "
                "breadcrumb, text, indexed_text, page_number, page_end, amendment_references, "
                "validation_status, effective_from, effective_to, checksum, embedding, "
                "embedding_model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, "
                "'pending_review', ?, ?, ?, ?::vector, ?)",
                (version_id, document_pk, a["position"], a["article_number"], a["article_label"],
                 a["chunk_index"], a["chunk_count"], a["book"], a["title_heading"], a["chapter"],
                 a["section"], a["breadcrumb"], a["text"], a["indexed_text"], a["page_number"],
                 a["page_end"], json.dumps(a["amendment_references"], ensure_ascii=False),
                 meta.effective_from, meta.effective_to, a["checksum"], a["embedding"],
                 embedding_model))

        _log(db, document_pk=document_pk, version_id=version_id, action="ingest", actor=actor,
             to_status="pending_review",
             details={"checksum": checksum, "units": len(articles),
                      "created_document": created_document, "original_filename": original_filename})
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
