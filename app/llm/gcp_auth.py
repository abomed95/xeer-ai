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
        _access.clear()


# --------------------------------------------------------------------------
# Jeton d'ACCÈS OAuth (API Google, ex. déclencher un Cloud Run Job)
# --------------------------------------------------------------------------
TOKEN_URL = ("http://metadata.google.internal/computeMetadata/v1/instance/"
             "service-accounts/default/token")
_access: dict[str, float | str] = {}


def fetch_access_token() -> tuple[str, float]:
    response = requests.get(TOKEN_URL, headers={"Metadata-Flavor": "Google"}, timeout=5)
    response.raise_for_status()
    data = response.json()
    return data["access_token"], time.time() + float(data.get("expires_in", 600))


def access_token(fetcher=fetch_access_token) -> str:
    now = time.time()
    with _lock:
        if _access and float(_access["exp"]) - REFRESH_MARGIN_SECONDS > now:
            return str(_access["token"])
    token, exp = fetcher()
    with _lock:
        _access.update(token=token, exp=exp)
    return token
