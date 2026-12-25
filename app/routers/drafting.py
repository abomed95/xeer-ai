"""Génération documentaire (phase 8) : routes sous /api/org/drafts.

Réservée aux organisations dont l'offre inclut `document_generation`. Générer
(org_admin, legal_editor, member) consomme le quota : 2 unités réservées (une
génération + une régénération éventuelle), ajustées aux appels réels, rendues
si aucun projet vérifiable n'est produit. Consulter et exporter (tous les rôles,
read_only compris) ne consomme rien.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import permissions
from app.drafting import export, service
from app.drafting.generator import DOC_TYPES, DraftingError, DraftRequest, generate
from app.engines.base import EngineUnavailableError
from app.llm.provider import LLMError
from app.permissions import OrgContext, require
from app.ratelimit import _client_ip as client_ip
from app.ratelimit import rate_limit_user
from app.services import audit, org_quota
from app.services.accounts import release_question, set_question_weight

router = APIRouter(prefix="/api/org/drafts", tags=["génération documentaire"])
RESERVED_CALLS = 2


class DraftIn(BaseModel):
    doc_type: Literal["note", "consultation", "courrier"]
    subject: str = Field(min_length=10, max_length=1500)
    facts: str = Field(default="", max_length=4000)
    recipient: str = Field(default="", max_length=300)
    sender: str = Field(default="", max_length=300)
    include_org_documents: bool = False
    template: str | None = Field(default=None, max_length=60)   # modèle de l'espace (phase 9)
    workspace_filter: bool = True


def _err(exc: Exception) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


@router.get("/types")
def types(ctx: OrgContext = Depends(require("drafting.view"))):
    return [{"code": k, "label": v["label"], "sections": list(v["sections"])}
            for k, v in DOC_TYPES.items()]


@router.post("", status_code=201,
             dependencies=[Depends(rate_limit_user("document_generation", 20, 3600))])
async def create_draft(payload: DraftIn, request: Request,
                       ctx: OrgContext = Depends(require("drafting.generate"))):
    if payload.include_org_documents and not permissions.org_allows(
            ctx.membership, "org.documents.search"):
        raise HTTPException(status_code=403, detail="Documents de l'organisation non "
                                                    "accessibles avec votre compte ou votre offre.")
    from app.engines import orchestrator

    try:
        engine = orchestrator.orchestrator.get("law")
    except EngineUnavailableError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    req = DraftRequest(doc_type=payload.doc_type, subject=payload.subject, facts=payload.facts,
                       recipient=payload.recipient, sender=payload.sender,
                       organization_id=ctx.organization_id,
                       include_org_documents=payload.include_org_documents,
                       workspace=ctx.membership.workspace if ctx.membership else "general",
                       template=payload.template, workspace_filter=payload.workspace_filter)
    reservation = org_quota.reserve(ctx, f"[rédaction] {DOC_TYPES[payload.doc_type]['label']}",
                                    RESERVED_CALLS, "La rédaction d'un projet")
    from app.llm import registry

    try:
        provider = registry.get_provider("drafting")
        from app.services import llm_usage

        with llm_usage.attribute(ctx.user["id"], ctx.organization_id):
            content, calls = await run_in_threadpool(generate, req, engine=engine,
                                                     provider=provider)
        draft = await run_in_threadpool(service.save, ctx.organization_id, content,
                                        provider=provider, llm_calls=calls,
                                        actor=ctx.user["email"])
    except DraftingError as exc:
        release_question(reservation)
        raise _err(exc) from exc
    except LLMError as exc:
        release_question(reservation)
        raise HTTPException(status_code=503, detail="Le service de rédaction est momentanément "
                                                    "indisponible. Réessayez plus tard.") from exc
    except Exception:
        release_question(reservation)
        raise
    if calls != RESERVED_CALLS:
        set_question_weight(reservation, calls)
    # Ni l'objet ni les faits dans le journal : seulement le type et l'identifiant.
    audit.record("document_generation", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="generated_document", target_id=draft["id"],
                 details={"doc_type": payload.doc_type, "template": payload.template,
                          "llm_calls": calls,
                          "warnings": content["warnings"],
                          "include_org_documents": payload.include_org_documents},
                 ip=client_ip(request))
    return draft


@router.get("")
def list_drafts(ctx: OrgContext = Depends(require("drafting.view"))):
    try:
        return service.list_drafts(ctx.organization_id)
    except DraftingError as exc:
        raise _err(exc) from exc


def _get(ctx: OrgContext, draft_id: int) -> dict:
    try:
        draft = service.get(ctx.organization_id, draft_id)
    except DraftingError as exc:
        raise _err(exc) from exc
    if draft is None:
        raise HTTPException(status_code=404, detail="Projet introuvable.")
    return draft


@router.get("/{draft_id}")
def get_draft(draft_id: int, ctx: OrgContext = Depends(require("drafting.view"))):
    return _get(ctx, draft_id)


@router.delete("/{draft_id}")
def delete_draft(draft_id: int, request: Request,
                 ctx: OrgContext = Depends(require("drafting.view"))):
    """Supprimer un projet : son auteur, ou l'administrateur de l'organisation."""
    draft = _get(ctx, draft_id)
    if ctx.role != "org_admin" and draft["created_by"] != ctx.user["email"]:
        raise HTTPException(status_code=403,
                            detail="Seuls l'auteur du projet et l'administrateur peuvent le supprimer.")
    if not service.delete(ctx.organization_id, draft_id):
        raise HTTPException(status_code=404, detail="Projet introuvable.")
    # Le journal garde la trace de la suppression, sans le contenu du projet.
    audit.record("delete", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="generated_document", target_id=draft_id,
                 details={"doc_type": draft["doc_type"], "created_by": draft["created_by"]},
                 ip=client_ip(request))
    return {"deleted": draft_id}


MEDIA = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "pdf": "application/pdf"}


@router.get("/{draft_id}/export")
def export_draft(draft_id: int, request: Request,
                 format: Literal["docx", "pdf"] = Query("docx"),
                 ctx: OrgContext = Depends(require("drafting.view"))):
    draft = _get(ctx, draft_id)
    content = draft["content"]
    data = export.to_docx(content) if format == "docx" else export.to_pdf(content)
    audit.record("export", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="generated_document", target_id=draft_id,
                 details={"format": format}, ip=client_ip(request))
    return Response(content=data, media_type=MEDIA[format], headers={
        "Content-Disposition": f'attachment; filename="{export.filename(content, format)}"',
        "Cache-Control": "no-store"})
