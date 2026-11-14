"""Routes de chat : questions au moteur RAG, conversations persistées, feedback."""
import logging

from fastapi import APIRouter, Depends, HTTPException

from app import config
from app.deps import get_current_user
from app.ratelimit import rate_limit_user
from app.schemas import AskRequest, AskResponse, FeedbackRequest, SourceItem
from app.services import conversations, rag
from app.services.accounts import (
    log_question,
    questions_used_this_month,
    questions_used_today,
    quota_for,
    release_question,
)

router = APIRouter(prefix="/api/chat", tags=["chat"])
log = logging.getLogger("xeer.chat")


@router.post("/ask", response_model=AskResponse)
def ask_question(
    payload: AskRequest,
    # Chaque question consomme des crédits OpenAI : on plafonne le débit par
    # utilisateur (le quota mensuel ne protège pas les comptes illimités).
    user: dict = Depends(rate_limit_user("ask", limit=20, window_seconds=60)),
):
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question vide.")

    # La question est RÉSERVÉE avant d'être traitée, puis comptée : deux
    # requêtes simultanées ne peuvent plus passer ensemble sous le quota
    # (vérifier puis consommer laissait une fenêtre entre les deux).
    quota = quota_for(user)
    reservation = log_question(user["id"], question)
    used = questions_used_this_month(user["id"])
    if quota is not None and used > quota:
        release_question(reservation)
        raise HTTPException(
            status_code=402,
            detail=(
                f"Quota gratuit atteint ({quota} questions/mois). "
                "Passez à Xeer AI Premium (10 $/mois) pour un accès illimité."
            ),
        )
    if questions_used_today(user["id"]) > config.DAILY_QUESTION_CAP:
        release_question(reservation)
        raise HTTPException(
            status_code=429,
            detail=(
                f"Limite quotidienne atteinte ({config.DAILY_QUESTION_CAP} "
                "questions par jour). Réessayez demain."
            ),
        )

    try:
        # conversation existante (vérifiée) ou nouvelle
        conv_id = (payload.conversation_id or "").strip()
        if conv_id:
            if conversations.get_conversation(conv_id, user["id"]) is None:
                raise HTTPException(status_code=404, detail="Conversation introuvable.")
        else:
            conv_id = conversations.create_conversation(user["id"], title=question)

        history = conversations.history_for_llm(conv_id, config.MAX_HISTORY_MESSAGES)
        answer, results = rag.answer_question(question, payload.top_k, history)
    except HTTPException:
        release_question(reservation)
        raise
    except Exception:  # noqa: BLE001 — RAG indisponible, OpenAI en erreur…
        # Une question sans réponse n'est pas décomptée. Le détail technique
        # (clé invalide, modèle introuvable…) va dans les journaux : le
        # renvoyer au client exposait la configuration du déploiement.
        release_question(reservation)
        log.exception("Question sans réponse", extra={"user_id": user["id"]})
        raise HTTPException(
            status_code=503,
            detail="Le service de réponse est momentanément indisponible. "
                   "Réessayez dans un instant.",
        )

    sources = [
        SourceItem(
            id=r["id"],
            page=str(r["meta"].get("page", "")),
            chunk_index=r["meta"].get("chunk_index"),
            source_file=r["meta"].get("source_file"),
            distance=r["dist"],
            score=r["score"],
            excerpt=rag.clean_excerpt(r["doc"]),
        )
        for r in results
    ]

    conversations.add_message(conv_id, "user", question)
    message_id = conversations.add_message(
        conv_id, "assistant", answer, sources=[s.model_dump() for s in sources]
    )

    return AskResponse(
        conversation_id=conv_id,
        message_id=message_id,
        question=question,
        answer=answer,
        sources=sources,
        questions_remaining=None if quota is None else max(0, quota - used),
    )


@router.get("/conversations")
def my_conversations(user: dict = Depends(get_current_user)):
    return {"conversations": conversations.list_conversations(user["id"])}


@router.get("/conversations/{conv_id}")
def conversation_messages(conv_id: str, user: dict = Depends(get_current_user)):
    conv = conversations.get_conversation(conv_id, user["id"])
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation introuvable.")
    return {
        "conversation_id": conv_id,
        "title": conv["title"],
        "messages": conversations.get_messages(conv_id),
    }


@router.delete("/conversations/{conv_id}")
def remove_conversation(conv_id: str, user: dict = Depends(get_current_user)):
    if not conversations.delete_conversation(conv_id, user["id"]):
        raise HTTPException(status_code=404, detail="Conversation introuvable.")
    return {"message": "Conversation supprimée", "conversation_id": conv_id}


@router.post("/messages/{message_id}/feedback")
def message_feedback(
    message_id: int, payload: FeedbackRequest, user: dict = Depends(get_current_user)
):
    if payload.rating not in (1, -1):
        raise HTTPException(status_code=400, detail="Le feedback doit être 1 ou -1.")
    if not conversations.set_feedback(message_id, user["id"], payload.rating):
        raise HTTPException(status_code=404, detail="Message introuvable.")
    return {"ok": True}
