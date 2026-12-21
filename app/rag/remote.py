"""En-têtes d'authentification vers un service de modèles distant (vLLM).

Mêmes modes que le fournisseur LLM (app/llm/provider.py) :
  - api_key         : clé dans Authorization (vLLM --api-key, sur site) ;
  - google_id_token : Cloud Run privé, jeton d'identité Google dans
                      X-Serverless-Authorization, clé éventuelle dans Authorization ;
  - none            : réseau privé de confiance uniquement.
"""
from urllib.parse import urlsplit

AUTH_MODES = ("api_key", "google_id_token", "none")


class RemoteServiceError(RuntimeError):
    """Service distant injoignable, en erreur ou mal configuré."""


def audience(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.scheme}://{parts.netloc}"


def auth_headers(base_url: str, api_key: str, auth: str, token_fetcher=None) -> dict[str, str]:
    if auth not in AUTH_MODES:
        raise RemoteServiceError(f"Mode d'authentification inconnu « {auth} ».")
    headers: dict[str, str] = {}
    if api_key and auth in ("api_key", "google_id_token"):
        headers["Authorization"] = f"Bearer {api_key}"
    if auth == "google_id_token":
        from app.llm import gcp_auth

        kwargs = {"fetcher": token_fetcher} if token_fetcher else {}
        try:
            token = gcp_auth.identity_token(audience(base_url), **kwargs)
        except Exception as exc:  # noqa: BLE001 — serveur de métadonnées injoignable
            raise RemoteServiceError(
                f"Jeton d'identité Google indisponible ({type(exc).__name__})") from exc
        headers["X-Serverless-Authorization"] = f"Bearer {token}"
    return headers
