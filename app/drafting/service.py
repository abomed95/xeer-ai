"""Projets générés : enregistrement et lecture (PostgreSQL + RLS, filtre explicite)."""
import json

from app import database
from app.database import get_db
from app.drafting.generator import DraftingError
from app.orgs import documents as org_documents


def _require_available() -> None:
    # Pas de chiffrement requis ici (contrairement aux fichiers privés) : PostgreSQL suffit.
    if not database.IS_POSTGRES:
        raise DraftingError("Génération documentaire : base PostgreSQL requise.", 503)


def _row(r) -> dict:
    d = dict(r)
    if isinstance(d.get("content"), str):
        d["content"] = json.loads(d["content"])
    if hasattr(d.get("created_at"), "isoformat"):
        d["created_at"] = d["created_at"].isoformat()
    return d


def save(organization_id: int, content: dict, *, provider, llm_calls: int, actor: str) -> dict:
    _require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        cur = db.execute(
            "INSERT INTO generated_documents (organization_id, doc_type, title, content, "
            "provider, model, llm_calls, created_by) VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?)",
            (organization_id, content["doc_type"], content["title"],
             json.dumps(content, ensure_ascii=False), getattr(provider, "name", None),
             getattr(provider, "model", None), llm_calls, actor))
        draft_id = cur.lastrowid
    return get(organization_id, draft_id)


def get(organization_id: int, draft_id: int) -> dict | None:
    _require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        row = db.execute("SELECT * FROM generated_documents WHERE id = ? AND organization_id = ?",
                         (draft_id, organization_id)).fetchone()
    return _row(row) if row else None


def delete(organization_id: int, draft_id: int) -> bool:
    """Suppression définitive d'un projet (demandée par son auteur ou l'org_admin)."""
    _require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        cur = db.execute("DELETE FROM generated_documents WHERE id = ? AND organization_id = ?",
                         (draft_id, organization_id))
        return (cur.rowcount or 0) > 0


def list_drafts(organization_id: int, limit: int = 50) -> list[dict]:
    _require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        rows = db.execute(
            "SELECT id, doc_type, title, llm_calls, created_by, created_at "
            "FROM generated_documents WHERE organization_id = ? ORDER BY id DESC LIMIT ?",
            (organization_id, limit)).fetchall()
    return [_row(r) for r in rows]
