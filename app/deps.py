"""Dépendances FastAPI : authentification et rôles."""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import config
from app.security import decode_token_payload, password_fingerprint
from app.services.accounts import ensure_demo_user, get_user_by_id

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentification requise.")
    payload = decode_token_payload(credentials.credentials)
    user_id = payload.get("uid") if payload else None
    if user_id is None:
        raise HTTPException(status_code=401, detail="Jeton invalide ou expiré.")
    user = get_user_by_id(user_id)
    # Jeton émis avant un changement de mot de passe : il ne vaut plus rien,
    # même s'il n'a pas expiré (cas d'un jeton volé).
    if (user is not None and payload.get("pv")
            and payload["pv"] != password_fingerprint(user["password_hash"])):
        raise HTTPException(status_code=401, detail="Session expirée. Reconnectez-vous.")
    if user is None:
        # En mode démo, la base peut ne pas persister entre les requêtes
        # (multi-instances / FS éphémère) : on re-matérialise l'utilisateur
        # pour que le parcours reste fonctionnel pour les testeurs.
        # Réservé à la démo DEMANDÉE : en repli (clé OpenAI absente), recréer
        # un compte à partir du seul identifiant du jeton n'a pas lieu d'être.
        if config.DEMO_MODE_EXPLICIT:
            user = ensure_demo_user(user_id)
        else:
            raise HTTPException(status_code=401, detail="Utilisateur introuvable.")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    # « admin » (historique) et « super_admin » (phase 6) : même rôle AMD Digital.
    from app.permissions import is_super_admin

    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Accès administrateur requis.")
    return user
