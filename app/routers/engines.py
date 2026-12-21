"""Routes des moteurs : liste des moteurs et chat par moteur explicite."""
from fastapi import APIRouter, Depends, HTTPException

from app.engines.orchestrator import orchestrator
from app.ratelimit import rate_limit_user
from app.schemas import AskRequest, AskResponse
from app.services import chat_flow

router = APIRouter(prefix="/api", tags=["engines"])


@router.get("/engines")
def list_engines():
    """Moteurs prévus et disponibilité. Publique : aucune donnée sensible."""
    return {"engines": orchestrator.describe()}


@router.post("/xeer/chat", response_model=AskResponse)
def xeer_chat(
    payload: AskRequest,
    # Même compteur que /api/chat/ask : changer de route ne double pas le débit.
    user: dict = Depends(rate_limit_user("ask", limit=20, window_seconds=60)),
):
    if payload.engine not in (None, "xeer"):
        raise HTTPException(
            status_code=400,
            detail=f"Cette route interroge le moteur « xeer », pas « {payload.engine} ».",
        )
    return chat_flow.ask(user, payload, "xeer")


@router.post("/law/chat", response_model=AskResponse)
def law_chat(
    payload: AskRequest,
    user: dict = Depends(rate_limit_user("ask", limit=20, window_seconds=60)),
):
    """Moteur Droit de Djibouti (authentification requise). 501 tant qu'il n'est pas activé."""
    if payload.engine not in (None, "law"):
        raise HTTPException(
            status_code=400,
            detail=f"Cette route interroge le moteur « law », pas « {payload.engine} ».",
        )
    return chat_flow.ask(user, payload, "law")


@router.post("/comparison/chat", response_model=AskResponse)
def comparison_chat(
    payload: AskRequest,
    user: dict = Depends(rate_limit_user("ask", limit=20, window_seconds=60)),
):
    """Mode comparatif : Xeer et Droit interrogés séparément, puis synthèse.

    3 appels LLM, décomptés comme 3 questions dans le quota. 501 tant que le
    moteur Droit n'est pas activé (la comparaison en dépend).
    """
    if payload.engine not in (None, "comparison"):
        raise HTTPException(
            status_code=400,
            detail=f"Cette route interroge le « mode comparatif », pas « {payload.engine} ».",
        )
    return chat_flow.ask(user, payload, "comparison")
