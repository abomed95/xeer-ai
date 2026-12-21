"""Embeddings du corpus de droit, interchangeables par configuration.

Le modèle est choisi par LAW_EMBEDDING_MODEL (défaut : BAAI/bge-m3, licence
MIT, 1024 dimensions) et n'a AUCUN lien avec celui de la collection Xeer
(paraphrase-multilingual-MiniLM-L12-v2), qui reste inchangé.

Backends :
  - local             : sentence-transformers dans le processus. Pour la CLI
                        d'ingestion et le sur-site. Un modèle de la taille de
                        bge-m3 (~2,3 Go en float32) ne tient pas dans le
                        conteneur API actuel (2 Gio) : voir docs/LAW_ENGINE.md.
  - openai_compatible : POST {base_url}/embeddings, ex. vLLM lancé avec
                        `--runner pooling` sur le modèle d'embeddings.

Chaque vecteur est normalisé (norme 1) : la distance cosinus de pgvector
(`<=>`) donne alors directement 1 - similarité.
"""
import math
import threading
from abc import ABC, abstractmethod

from app import config
from app.rag.remote import RemoteServiceError, auth_headers


class Embedder(ABC):
    model: str

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Vecteurs normalisés des passages à indexer."""

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([config.LAW_EMBEDDING_QUERY_PREFIX + text])[0]


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        raise ValueError("Vecteur d'embedding nul.")
    return [x / norm for x in vector]


def to_pgvector(vector: list[float]) -> str:
    """Littéral pgvector ('[0.1,0.2,…]'), passé en paramètre puis casté en ::vector."""
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


class LocalEmbedder(Embedder):
    def __init__(self, model: str, batch_size: int = 16) -> None:
        self.model = model
        self.batch_size = batch_size
        self._st = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._st is None:
                from sentence_transformers import SentenceTransformer

                self._st = SentenceTransformer(self.model)
        return self._st

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        model = self._load()
        vectors = model.encode(texts, batch_size=self.batch_size,
                               normalize_embeddings=True, show_progress_bar=False)
        return [normalize([float(x) for x in v]) for v in vectors]


class OpenAICompatibleEmbedder(Embedder):
    def __init__(self, *, base_url: str, model: str, api_key: str = "", auth: str = "api_key",
                 timeout: float = 30.0, batch_size: int = 32, token_fetcher=None) -> None:
        if not base_url:
            raise RemoteServiceError("LAW_EMBEDDING_BASE_URL manquante.")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.auth = auth
        self.timeout = timeout
        self.batch_size = batch_size
        self._token_fetcher = token_fetcher

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        import requests

        out: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            headers = auth_headers(self.base_url, self.api_key, self.auth, self._token_fetcher)
            try:
                resp = requests.post(f"{self.base_url}/embeddings", timeout=self.timeout,
                                     headers=headers, json={"model": self.model, "input": batch})
            except requests.RequestException as exc:
                raise RemoteServiceError(f"Service d'embeddings injoignable ({type(exc).__name__})") from exc
            if resp.status_code != 200:
                raise RemoteServiceError(f"Service d'embeddings : HTTP {resp.status_code}")
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            if len(data) != len(batch):
                raise RemoteServiceError("Service d'embeddings : nombre de vecteurs inattendu.")
            out.extend(normalize([float(x) for x in d["embedding"]]) for d in data)
        return out


_embedder: Embedder | None = None
_lock = threading.Lock()


def build_embedder() -> Embedder:
    backend = config.LAW_EMBEDDING_BACKEND
    if backend == "local":
        return LocalEmbedder(config.LAW_EMBEDDING_MODEL)
    if backend == "openai_compatible":
        return OpenAICompatibleEmbedder(
            base_url=config.LAW_EMBEDDING_BASE_URL, model=config.LAW_EMBEDDING_MODEL,
            api_key=config.LAW_EMBEDDING_API_KEY, auth=config.LAW_EMBEDDING_AUTH,
            timeout=config.LAW_EMBEDDING_TIMEOUT)
    raise ValueError(f"LAW_EMBEDDING_BACKEND inconnu : « {backend} ».")


def get_embedder() -> Embedder:
    global _embedder
    with _lock:
        if _embedder is None:
            _embedder = build_embedder()
        return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Remplace l'embedder (tests) ; None pour revenir à la configuration."""
    global _embedder
    with _lock:
        _embedder = embedder
