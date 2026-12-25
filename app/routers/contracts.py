"""Analyse de contrats (phase 7) : routes sous /api/org/documents/{id}/analyses.

Réservée aux organisations dont l'offre inclut `contract_analysis`. Lancer une
analyse (org_admin, legal_editor, member) consomme le quota comme des questions :
une unité par appel LLM (une par section du texte), réservée avant, ajustée après.
Consulter (tous les rôles, read_only compris) ne consomme rien.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.contracts import service
from app.contracts.analysis import ContractAnalysisError
from app.llm.provider import LLMError
from app.orgs import documents as org_documents
from app.permissions import OrgContext, require
from app.ratelimit import _client_ip as client_ip
from app.ratelimit import rate_limit_user
from app.services import audit, org_quota
from app.services.accounts import release_question, set_question_weight

router = APIRouter(prefix="/api/org", tags=["analyse de contrats"])


def _err(exc: Exception) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


@router.post("/documents/{document_id}/analyses", status_code=201,
             dependencies=[Depends(rate_limit_user("contract_analysis", 10, 3600))])
async def run_analysis(document_id: int, request: Request,
                       ctx: OrgContext = Depends(require("contracts.analyze"))):
    try:
        weight = await run_in_threadpool(service.estimated_calls, ctx.organization_id,
                                         document_id)
    except (ContractAnalysisError, org_documents.OrgDocumentError) as exc:
        raise _err(exc) from exc
    reservation = org_quota.reserve(ctx, f"[analyse de contrat] document {document_id}",
                                    weight, "L'analyse de ce contrat")
    try:
        from app.services import llm_usage

        with llm_usage.attribute(ctx.user["id"], ctx.organization_id):
            analysis = await run_in_threadpool(service.run, ctx.organization_id, document_id,
                                               actor=ctx.user["email"])
    except (ContractAnalysisError, org_documents.OrgDocumentError) as exc:
        release_question(reservation)
        raise _err(exc) from exc
    except LLMError as exc:
        release_question(reservation)
        raise HTTPException(status_code=503, detail="Le service d'analyse est momentanément "
                                                    "indisponible. Réessayez plus tard.") from exc
    except Exception:
        release_question(reservation)
        raise
    if analysis["llm_calls"] != weight:
        set_question_weight(reservation, max(1, analysis["llm_calls"]))
    audit.record("contract_analysis", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="org_document", target_id=document_id,
                 details={"analysis_id": analysis["id"], "status": analysis["status"],
                          "llm_calls": analysis["llm_calls"]}, ip=client_ip(request))
    return analysis


@router.get("/documents/{document_id}/analyses")
def list_analyses(document_id: int, ctx: OrgContext = Depends(require("contracts.view"))):
    try:
        if org_documents.get_document(ctx.organization_id, document_id) is None:
            raise HTTPException(status_code=404, detail="Document introuvable.")
        return service.list_for_document(ctx.organization_id, document_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc


@router.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: int, ctx: OrgContext = Depends(require("contracts.view"))):
    try:
        analysis = service.get(ctx.organization_id, analysis_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc
    if analysis is None:
        raise HTTPException(status_code=404, detail="Analyse introuvable.")
    return analysis
