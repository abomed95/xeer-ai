"""Routes de chat : questions au moteur RAG, conversations persistées, feedback."""
from fastapi import APIRouter, Depends, HTTPException

from app.deps import get_current_user
from app.engines.comparison_engine import readable, split_blocks
from app.ratelimit import rate_limit_user
from app.schemas import AskRequest, AskResponse, FeedbackRequest
from app.services import chat_flow, conversations

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("/ask", response_model=AskResponse)
def ask_question(
    payload: AskRequest,
    # Chaque question consomme des crédits OpenAI : on plafonne le débit par
    # utilisateur (le quota mensuel ne protège pas les comptes illimités).
    # Compteur « ask » partagé avec /api/<moteur>/chat.
    user: dict = Depends(rate_limit_user("ask", limit=20, window_seconds=60)),
):
    """Route historique (PWA, APK Android) : moteur « xeer » sauf demande explicite."""
    return chat_flow.ask(user, payload, payload.engine or "xeer")


@router.get("/conversations")
def my_conversations(user: dict = Depends(get_current_user)):
    return {"conversations": conversations.list_conversations(user["id"])}


@router.get("/conversations/{conv_id}")
def conversation_messages(conv_id: str, user: dict = Depends(get_current_user)):
    conv = conversations.get_conversation(conv_id, user["id"])
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation introuvable.")
    messages = conversations.get_messages(conv_id)
    if conv.get("engine") == "comparison":
        # Réponses comparatives : trois blocs, sources réparties par moteur.
        # « content » reste un texte lisible pour les clients qui ignorent
        # « blocks » (anciennes versions de la PWA).
        for m in messages:
            parsed = split_blocks(m["content"]) if m["role"] == "assistant" else None
            if parsed:
                for b in parsed:
                    b["answer"] = b.pop("text")
                    b["sources"] = [s for s in m["sources"] if s.get("engine") == b["engine"]]
                m["blocks"] = parsed
                m["content"] = readable(m["content"])
    return {
        "conversation_id": conv_id,
        "title": conv["title"],
        "engine": conv.get("engine", "xeer"),
        "messages": messages,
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
