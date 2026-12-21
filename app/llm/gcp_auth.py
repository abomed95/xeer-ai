"""Jeton d'identité Google pour appeler un service Cloud Run PRIVÉ.

Sur Cloud Run, le serveur de métadonnées délivre au compte de service de
l'instance un jeton d'identité pour une audience donnée (l'URL du service
appelé). Aucune dépendance de plus : `requests` est déjà utilisé.
"""
import base64
import json
import threading
import time

import requests

METADATA_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/"
    "service-accounts/default/identity"
)
# Renouvelé avant l'expiration (1 h) pour ne jamais envoyer un jeton périmé.
REFRESH_MARGIN_SECONDS = 300

_cache: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def _expiry(token: str) -> float:
    """Date d'expiration lue dans le jeton (JWT), sans vérifier la signature :
    elle sert seulement à savoir quand en redemander un."""
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(data["exp"])
    except (IndexError, KeyError, ValueError):
        return time.time() + 600


def fetch_identity_token(audience: str) -> str:
    response = requests.get(
        METADATA_URL,
        params={"audience": audience, "format": "full"},
        headers={"Metadata-Flavor": "Google"},
        timeout=5,
    )
    response.raise_for_status()
    return response.text.strip()


def identity_token(audience: str, fetcher=fetch_identity_token) -> str:
    now = time.time()
    with _lock:
        cached = _cache.get(audience)
        if cached and cached[1] - REFRESH_MARGIN_SECONDS > now:
            return cached[0]
    token = fetcher(audience)
    with _lock:
        _cache[audience] = (token, _expiry(token))
    return token


def clear_cache() -> None:
    with _lock:
        _cache.clear()
