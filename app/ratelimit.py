"""Limitation de débit par fenêtre glissante.

Deux risques concrets sans limitation :
* le formulaire de connexion est exposé au bruteforce de mots de passe ;
* chaque appel à `/api/chat/ask` consomme des crédits OpenAI, donc de l'argent
  réel — un client Premium (quota illimité) ou un script peut faire exploser la
  facture.

Les compteurs vivent en mémoire, donc **par instance**. C'est suffisant avec
`instance_count: 1` (la configuration DigitalOcean actuelle). Au-delà, il faudra
un magasin partagé (Redis) pour que la limite soit globale.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request

from app import config
from app.deps import get_current_user

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()
_MAX_KEYS = 20_000


def client_ip_from_forwarded(header: str, trusted_hops: int) -> str | None:
    """IP cliente lue dans `X-Forwarded-For`, de DROITE à gauche.

    Chaque proxy ajoute à la fin l'adresse qu'il a vue. Les entrées de gauche
    viennent du client : s'y fier (ce que faisait l'ancien code) permettait de
    contourner toute limite en changeant simplement l'en-tête à chaque requête.
    """
    parts = [p.strip() for p in header.split(",") if p.strip()]
    if not parts:
        return None
    index = max(0, len(parts) - max(1, trusted_hops))
    return parts[index]


def _client_ip(request: Request) -> str:
    """IP de l'appelant, en tenant compte du ou des proxys de confiance."""
    forwarded = client_ip_from_forwarded(
        request.headers.get("x-forwarded-for", ""), config.TRUSTED_PROXY_HOPS
    )
    if forwarded:
        return forwarded
    return request.client.host if request.client else "inconnu"


def _check(key: str, limit: int, window_seconds: int) -> None:
    now = time.monotonic()
    with _lock:
        # Borne la mémoire : sans purge, chaque nouvelle IP resterait à vie.
        if len(_hits) > _MAX_KEYS:
            for stale in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
                del _hits[stale]
        timestamps = _hits[key]
        # Purge les appels sortis de la fenêtre.
        while timestamps and now - timestamps[0] > window_seconds:
            timestamps.popleft()
        if len(timestamps) >= limit:
            retry_after = max(1, int(window_seconds - (now - timestamps[0])))
            raise HTTPException(
                status_code=429,
                detail=(
                    "Trop de requêtes. Réessayez dans "
                    f"{retry_after} seconde(s)."
                ),
                headers={"Retry-After": str(retry_after)},
            )
        timestamps.append(now)


def reset() -> None:
    """Vide les compteurs — utilisé par les tests."""
    with _lock:
        _hits.clear()


def rate_limit(name: str, limit: int, window_seconds: int):
    """Dépendance FastAPI limitant par adresse IP.

    `name` isole les compteurs d'une route des autres.
    """

    def dependency(request: Request) -> None:
        if not config.RATE_LIMIT_ENABLED:
            return
        _check(f"{name}:ip:{_client_ip(request)}", limit, window_seconds)

    return dependency


def rate_limit_user(name: str, limit: int, window_seconds: int):
    """Dépendance FastAPI limitant par utilisateur authentifié.

    Renvoie l'utilisateur courant, pour remplacer `get_current_user` sur la
    route sans authentifier deux fois.
    """

    def dependency(user: dict = Depends(get_current_user)) -> dict:
        if config.RATE_LIMIT_ENABLED:
            _check(f"{name}:user:{user['id']}", limit, window_seconds)
        return user

    return dependency
