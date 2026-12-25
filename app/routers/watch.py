"""Veille réglementaire (phase 10) : /api/watch/...

Tout utilisateur connecté peut suivre un article du corpus PUBLIC publié (les
mêmes articles que ceux que les réponses citent et que /api/sources ouvre).
Chaque route est filtrée par l'utilisateur courant côté serveur.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.deps import get_current_user
from app.services import watch

router = APIRouter(prefix="/api/watch", tags=["watch"])


class FollowIn(BaseModel):
    article_id: int = Field(ge=1)
    # « article » : cet article ; « document » : tout le texte qui le contient.
    scope: Literal["article", "document"] = "article"


def _err(exc: watch.WatchError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


class EmailPrefIn(BaseModel):
    watch_email: bool


def _email_state(user_id: int) -> dict:
    """Phase 18 : l'option n'est proposée que si l'envoi d'emails est configuré."""
    from app.notify import mailer, outbox

    ready = mailer.configured()[0]
    return {"email_available": ready,
            "watch_email": outbox.watch_email_enabled(user_id) if ready else False}


@router.get("/status")
def status(user: dict = Depends(get_current_user)):
    ok, reason = watch.available()
    return {"available": ok, "reason": None if ok else reason,
            "unread": watch.unread_count(user["id"]) if ok else 0,
            **(_email_state(user["id"]) if ok else {"email_available": False,
                                                     "watch_email": False})}


@router.put("/email")
def set_email(payload: EmailPrefIn, user: dict = Depends(get_current_user)):
    """Recevoir (ou non) les alertes par email. Désactivé par défaut : consentement explicite."""
    from app.notify import mailer, outbox

    ok, _ = watch.available()
    if not ok or not mailer.configured()[0]:
        raise HTTPException(status_code=409,
                            detail="L'envoi d'emails n'est pas activé sur ce serveur.")
    return {"watch_email": outbox.set_watch_email(user["id"], payload.watch_email)}


@router.get("/follows")
def follows(user: dict = Depends(get_current_user)):
    try:
        return watch.list_follows(user["id"])
    except watch.WatchError as exc:
        raise _err(exc) from exc


@router.post("/follows", status_code=201)
def follow(payload: FollowIn, user: dict = Depends(get_current_user)):
    try:
        return watch.follow(user["id"], payload.article_id, payload.scope)
    except watch.WatchError as exc:
        raise _err(exc) from exc


@router.get("/follows/by-article/{article_id}")
def following(article_id: int, user: dict = Depends(get_current_user)):
    try:
        return watch.is_following(user["id"], article_id)
    except watch.WatchError as exc:
        raise _err(exc) from exc


@router.delete("/follows/{follow_id}")
def unfollow(follow_id: int, user: dict = Depends(get_current_user)):
    try:
        if not watch.unfollow(user["id"], follow_id):
            raise HTTPException(status_code=404, detail="Suivi introuvable.")
    except watch.WatchError as exc:
        raise _err(exc) from exc
    return {"deleted": follow_id}


@router.get("/alerts")
def alerts(unread: bool = False, user: dict = Depends(get_current_user)):
    try:
        return watch.list_alerts(user["id"], unread_only=unread)
    except watch.WatchError as exc:
        raise _err(exc) from exc


@router.post("/alerts/read-all")
def read_all(user: dict = Depends(get_current_user)):
    try:
        return {"marked": watch.mark_all_read(user["id"])}
    except watch.WatchError as exc:
        raise _err(exc) from exc


@router.get("/alerts/{alert_id}")
def alert(alert_id: int, user: dict = Depends(get_current_user)):
    try:
        return watch.get_alert(user["id"], alert_id)
    except watch.WatchError as exc:
        raise _err(exc) from exc
