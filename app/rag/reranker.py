"""Reranker (cross-encoder) optionnel du moteur Droit.

LAW_RERANKER_BACKEND :
  - none  (défaut) : ordre de la recherche hybride conservé ;
  - local : sentence_transformers.CrossEncoder (ex. BAAI/bge-reranker-v2-m3,
            licence Apache-2.0, ~2,3 Go : CLI ou sur site, pas le conteneur API
            actuel) ;
  - http  : POST {base_url}/rerank, API de rerank de vLLM (`--runner pooling`).

Le score renvoyé est normalisé entre 0 et 1 (sigmoïde pour le backend local,
déjà dans [0, 1] chez vLLM pour bge-reranker), comparé à LAW_MIN_RERANK_SCORE.
"""
import math
import threading
from abc import ABC, abstractmethod

from app import config
from app.rag.remote import RemoteServiceError, auth_headers


class Reranker(ABC):
    model: str

    @abstractmethod
    def scores(self, query: str, documents: list[str]) -> list[float]:
        """Un score de pertinence dans [0, 1] par document, dans l'ordre donné."""


class LocalReranker(Reranker):
    def __init__(self, model: str) -> None:
        self.model = model
        self._ce = None
        self._lock = threading.Lock()

    def scores(self, query: str, documents: list[str]) -> list[float]:
        with self._lock:
            if self._ce is None:
                from sentence_transformers import CrossEncoder

                self._ce = CrossEncoder(self.model)
        raw = self._ce.predict([(query, d) for d in documents], show_progress_bar=False)
        return [1 / (1 + math.exp(-float(x))) for x in raw]


class HttpReranker(Reranker):
    def __init__(self, *, base_url: str, model: str, api_key: str = "", auth: str = "api_key",
                 timeout: float = 30.0, token_fetcher=None) -> None:
        if not base_url:
            raise RemoteServiceError("LAW_RERANKER_BASE_URL manquante.")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.auth = auth
        self.timeout = timeout
        self._token_fetcher = token_fetcher

    def scores(self, query: str, documents: list[str]) -> list[float]:
        import requests

        headers = auth_headers(self.base_url, self.api_key, self.auth, self._token_fetcher)
        try:
            resp = requests.post(f"{self.base_url}/rerank", timeout=self.timeout, headers=headers,
                                 json={"model": self.model, "query": query,
                                       "documents": documents, "return_documents": False})
        except requests.RequestException as exc:
            raise RemoteServiceError(f"Reranker injoignable ({type(exc).__name__})") from exc
        if resp.status_code != 200:
            raise RemoteServiceError(f"Reranker : HTTP {resp.status_code}")
        out = [0.0] * len(documents)
        for item in resp.json()["results"]:
            out[int(item["index"])] = float(item["relevance_score"])
        return out


_reranker: Reranker | None = None
_configured = False
_lock = threading.Lock()


def build_reranker() -> Reranker | None:
    backend = config.LAW_RERANKER_BACKEND
    if backend == "none":
        return None
    if backend == "local":
        return LocalReranker(config.LAW_RERANKER_MODEL)
    if backend == "http":
        return HttpReranker(base_url=config.LAW_RERANKER_BASE_URL, model=config.LAW_RERANKER_MODEL,
                            api_key=config.LAW_RERANKER_API_KEY, auth=config.LAW_RERANKER_AUTH,
                            timeout=config.LAW_EMBEDDING_TIMEOUT)
    raise ValueError(f"LAW_RERANKER_BACKEND inconnu : « {backend} ».")


def get_reranker() -> Reranker | None:
    global _reranker, _configured
    with _lock:
        if not _configured:
            _reranker = build_reranker()
            _configured = True
        return _reranker


def set_reranker(reranker: Reranker | None, *, configured: bool = True) -> None:
    """Remplace le reranker (tests). configured=False : relire la configuration."""
    global _reranker, _configured
    with _lock:
        _reranker = reranker
        _configured = configured
