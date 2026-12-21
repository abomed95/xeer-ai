"""Analyses de contrats : chargement du texte, quota, enregistrement (PostgreSQL + RLS).

Toujours dans le contexte de l'organisation de l'utilisateur (org_scope) ET avec
un filtre organization_id explicite : un identifiant de document ou d'analyse
forgé d'une autre organisation donne « introuvable ».
"""
import json
import logging

from app.contracts.analysis import Chunk, ContractAnalysisError, analyze
from app.database import get_db
from app.orgs import documents as org_documents

log = logging.getLogger("xeer.contracts")


def load_chunks(organization_id: int, document_id: int) -> tuple[dict, list[Chunk], int]:
    """(document, extraits non signalés dans l'ordre, nombre d'extraits signalés exclus)."""
    doc = org_documents.get_document(organization_id, document_id)
    if doc is None:
        raise ContractAnalysisError("Document introuvable.", 404)
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        rows = [dict(r) for r in db.execute(
            "SELECT chunk_index, page_number, text, injection_flags = '[]'::jsonb AS clean "
            "FROM document_chunks WHERE organization_id = ? AND document_id = ? "
            "ORDER BY chunk_index", (organization_id, document_id)).fetchall()]
    chunks = [Chunk(r["chunk_index"], r["page_number"], r["text"]) for r in rows if r["clean"]]
    return doc, chunks, sum(1 for r in rows if not r["clean"])


def estimated_calls(organization_id: int, document_id: int) -> int:
    """Appels LLM prévus (une requête par section), pour réserver le quota."""
    from app import config
    from app.contracts.analysis import sections

    _, chunks, _ = load_chunks(organization_id, document_id)
    return max(1, min(len(sections(chunks)), config.CONTRACT_MAX_SECTIONS))


def run(organization_id: int, document_id: int, *, actor: str, provider=None) -> dict:
    org_documents._require_available()
    doc, chunks, flagged = load_chunks(organization_id, document_id)
    if provider is None:
        from app.llm import registry

        provider = registry.get_provider("contracts")
    result, report, status = analyze(chunks, title=doc["title"], provider=provider,
                                     excluded_flagged=flagged)
    result["document"] = {"id": doc["id"], "title": doc["title"],
                          "filename": doc["original_filename"]}
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        cur = db.execute(
            "INSERT INTO contract_analyses (organization_id, document_id, status, result, "
            "provider, model, llm_calls, created_by) VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?)",
            (organization_id, document_id, status, json.dumps(result, ensure_ascii=False),
             getattr(provider, "name", None), getattr(provider, "model", None),
             report.llm_calls, actor))
        analysis_id = cur.lastrowid
    return get(organization_id, analysis_id)


def _row(r) -> dict:
    d = dict(r)
    if isinstance(d.get("result"), str):
        d["result"] = json.loads(d["result"])
    if hasattr(d.get("created_at"), "isoformat"):
        d["created_at"] = d["created_at"].isoformat()
    return d


def get(organization_id: int, analysis_id: int) -> dict | None:
    org_documents._require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        row = db.execute("SELECT * FROM contract_analyses WHERE id = ? AND organization_id = ?",
                         (analysis_id, organization_id)).fetchone()
    return _row(row) if row else None


def list_for_document(organization_id: int, document_id: int) -> list[dict]:
    org_documents._require_available()
    with get_db() as db:
        org_documents.org_scope(db, organization_id)
        rows = db.execute(
            "SELECT id, document_id, status, llm_calls, created_by, created_at "
            "FROM contract_analyses WHERE organization_id = ? AND document_id = ? "
            "ORDER BY id DESC", (organization_id, document_id)).fetchall()
    return [_row(r) for r in rows]
