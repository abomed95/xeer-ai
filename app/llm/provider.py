"""Fournisseurs LLM interchangeables.

- CurrentProvider : le fournisseur déjà utilisé par Xeer (API OpenAI,
  OPENAI_MODEL), mêmes paramètres.
- OpenAICompatibleProvider : un serveur exposant l'API compatible OpenAI
  (vLLM servant Qwen, en Cloud Run privé ou sur site). Le SDK `openai` déjà
  présent suffit : aucune nouvelle dépendance.
- FallbackProvider : bascule vers un fournisseur de secours quand le principal
  est indisponible (délai dépassé, injoignable, surcharge, erreur 5xx), en
  journalisant CHAQUE bascule. Une erreur de requête (4xx) ne bascule pas :
  elle signale un défaut à corriger, pas une panne.

Le moteur Xeer appelle toujours son client OpenAI dans app/services/rag.py
(non modifié) : CurrentProvider en reproduit le comportement pour les nouveaux
moteurs, sans toucher au pipeline existant.
"""
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("xeer.llm")

# Bloc de raisonnement de Qwen3 (mode « thinking »). Ne doit jamais atteindre
# l'utilisateur : il n'est pas sourcé et peut contredire la réponse finale.
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


def strip_thinking(text: str) -> str:
    text = _THINK_RE.sub("", text)
    # Bloc ouvert jamais refermé (réponse tronquée par max_tokens) : rien de fiable.
    if re.search(r"<think>", text, re.IGNORECASE):
        text = re.split(r"<think>", text, flags=re.IGNORECASE)[0]
    return text.strip()


class LLMError(Exception):
    """Erreur LLM qui ne justifie pas de bascule (requête invalide, configuration)."""


class LLMUnavailableError(LLMError):
    """Fournisseur indisponible : délai dépassé, injoignable, surchargé, 5xx."""


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    fallback_used: bool = False


class LLMProvider(ABC):
    name: str
    model: str
    max_tokens: int
    temperature: float
    timeout: float

    @abstractmethod
    def chat(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
             temperature: float | None = None, timeout: float | None = None,
             thinking: bool = False) -> LLMResponse:
        """Réponse complète."""

    @abstractmethod
    def stream(self, messages: list[dict[str, str]], *, max_tokens: int | None = None,
               temperature: float | None = None, timeout: float | None = None,
               thinking: bool = False) -> Iterator[str]:
        """Réponse fragment par fragment."""


def _classify(exc: Exception, provider: str) -> LLMError:
    """Traduit une erreur du SDK en erreur « bascule » ou « pas de bascule »."""
    import openai

    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError,
                        openai.RateLimitError, openai.InternalServerError)):
        return LLMUnavailableError(f"{provider} indisponible : {type(exc).__name__}")
    if isinstance(exc, openai.APIStatusError) and exc.status_code >= 500:
        return LLMUnavailableError(f"{provider} indisponible : HTTP {exc.status_code}")
    return LLMError(f"{provider} : {type(exc).__name__}")


class _OpenAIStyleProvider(LLMProvider):
    """Base commune : tout passe par le SDK `openai`."""

    def __init__(self, *, name: str, model: str, api_key: str, base_url: str | None,
                 max_tokens: int, temperature: float, timeout: float) -> None:
        self.name = name
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout
        self._api_key = api_key
        self._base_url = base_url
        self._client = None

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI

            # Pas de nouvel essai dans le SDK : la bascule de secours s'en charge,
            # et un essai caché doublerait la latence avant elle.
            self._client = OpenAI(api_key=self._api_key or "absente",
                                  base_url=self._base_url, timeout=self.timeout,
                                  max_retries=0)
        return self._client

    def _request_options(self, thinking: bool) -> dict[str, Any]:
        return {}

    def _params(self, messages, max_tokens, temperature, timeout, thinking) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens or self.max_tokens,
            "temperature": self.temperature if temperature is None else temperature,
            "timeout": timeout or self.timeout,
        }
        params.update(self._request_options(thinking))
        return params

    def chat(self, messages, *, max_tokens=None, temperature=None, timeout=None,
             thinking=False) -> LLMResponse:
        try:
            response = self._get_client().chat.completions.create(
                **self._params(messages, max_tokens, temperature, timeout, thinking)
            )
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001 — classé juste en dessous
            raise _classify(exc, self.name) from exc
        usage = {}
        if getattr(response, "usage", None) is not None:
            usage = {"prompt_tokens": response.usage.prompt_tokens or 0,
                     "completion_tokens": response.usage.completion_tokens or 0}
        text = response.choices[0].message.content or ""
        return LLMResponse(text=strip_thinking(text), provider=self.name,
                           model=self.model, usage=usage)

    def stream(self, messages, *, max_tokens=None, temperature=None, timeout=None,
               thinking=False) -> Iterator[str]:
        try:
            chunks = self._get_client().chat.completions.create(
                stream=True,
                **self._params(messages, max_tokens, temperature, timeout, thinking),
            )
            yield from _ThinkingFilter().feed_all(
                c.choices[0].delta.content or ""
                for c in chunks if c.choices and c.choices[0].delta
            )
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _classify(exc, self.name) from exc


class _ThinkingFilter:
    """Retire les blocs <think>…</think> d'un flux, même coupés entre fragments."""

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self._buffer = ""
        self._inside = False

    def feed_all(self, pieces) -> Iterator[str]:
        for piece in pieces:
            out = self.feed(piece)
            if out:
                yield out
        # Fin de flux : un bloc resté ouvert est jeté, un texte en attente rendu.
        if not self._inside and self._buffer:
            yield self._buffer

    def feed(self, piece: str) -> str:
        self._buffer += piece
        out = []
        while True:
            marker = self.CLOSE if self._inside else self.OPEN
            index = self._buffer.lower().find(marker)
            if index >= 0:
                if not self._inside:
                    out.append(self._buffer[:index])
                self._buffer = self._buffer[index + len(marker):]
                if self._inside:
                    self._buffer = self._buffer.lstrip()
                self._inside = not self._inside
                continue
            # Garder en réserve un début possible de balise coupée.
            keep = 0
            for size in range(min(len(marker) - 1, len(self._buffer)), 0, -1):
                if marker.startswith(self._buffer[-size:].lower()):
                    keep = size
                    break
            if not self._inside:
                out.append(self._buffer[:len(self._buffer) - keep])
            self._buffer = self._buffer[len(self._buffer) - keep:] if keep else ""
            return "".join(out)


class CurrentProvider(_OpenAIStyleProvider):
    """Le fournisseur actuel de Xeer : API OpenAI, mêmes réglages que rag.py."""

    def __init__(self, *, api_key: str, model: str, timeout: float,
                 max_tokens: int = 500, temperature: float = 0.1) -> None:
        super().__init__(name="current", model=model, api_key=api_key, base_url=None,
                         max_tokens=max_tokens, temperature=temperature, timeout=timeout)


class OpenAICompatibleProvider(_OpenAIStyleProvider):
    """Serveur compatible OpenAI (vLLM).

    auth :
      - "api_key"         : clé dans Authorization (vLLM --api-key ; déploiement sur site) ;
      - "google_id_token" : Cloud Run privé. Le jeton d'identité Google part dans
        X-Serverless-Authorization (vérifié par Cloud Run), la clé éventuelle
        reste dans Authorization pour vLLM ;
      - "none"            : réseau privé de confiance uniquement.
    """

    AUTH_MODES = ("api_key", "google_id_token", "none")

    def __init__(self, *, base_url: str, model: str, api_key: str = "", auth: str = "api_key",
                 max_tokens: int = 1024, temperature: float = 0.1, timeout: float = 60.0,
                 thinking_supported: bool = True, token_fetcher=None,
                 name: str = "vllm") -> None:
        if not base_url:
            raise LLMError(f"{name} : URL du serveur manquante (VLLM_BASE_URL).")
        if auth not in self.AUTH_MODES:
            raise LLMError(f"{name} : mode d'authentification inconnu « {auth} ».")
        super().__init__(name=name, model=model, api_key=api_key, base_url=base_url,
                         max_tokens=max_tokens, temperature=temperature, timeout=timeout)
        self.auth = auth
        self.thinking_supported = thinking_supported
        self._token_fetcher = token_fetcher

    def _audience(self) -> str:
        # L'audience d'un service Cloud Run est son URL racine, sans /v1.
        from urllib.parse import urlsplit

        parts = urlsplit(self._base_url)
        return f"{parts.scheme}://{parts.netloc}"

    def _request_options(self, thinking: bool) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if self.thinking_supported:
            # Qwen3 : le mode « thinking » se règle par le gabarit de conversation.
            # Coupé par défaut pour le RAG (tokens et latence), activable à la demande.
            options["extra_body"] = {"chat_template_kwargs": {"enable_thinking": thinking}}
        if self.auth == "google_id_token":
            from app.llm import gcp_auth

            kwargs = {"fetcher": self._token_fetcher} if self._token_fetcher else {}
            try:
                token = gcp_auth.identity_token(self._audience(), **kwargs)
            except Exception as exc:  # noqa: BLE001 — métadonnées injoignables
                raise LLMUnavailableError(
                    f"{self.name} : jeton d'identité Google indisponible ({type(exc).__name__})"
                ) from exc
            options["extra_headers"] = {"X-Serverless-Authorization": f"Bearer {token}"}
        return options


class FallbackProvider(LLMProvider):
    """Fournisseur principal, puis secours si le principal est indisponible."""

    def __init__(self, primary: LLMProvider, fallback: LLMProvider, engine: str) -> None:
        self.primary = primary
        self.fallback = fallback
        self.engine = engine
        self.name = f"{primary.name}+secours:{fallback.name}"
        self.model = primary.model
        self.max_tokens = primary.max_tokens
        self.temperature = primary.temperature
        self.timeout = primary.timeout

    def _log_fallback(self, exc: Exception) -> None:
        log.warning(
            "Bascule LLM vers le fournisseur de secours",
            extra={"engine": self.engine, "primary": self.primary.name,
                   "fallback": self.fallback.name, "reason": str(exc)},
        )

    def chat(self, messages, **kwargs) -> LLMResponse:
        try:
            return self.primary.chat(messages, **kwargs)
        except LLMUnavailableError as exc:
            self._log_fallback(exc)
        # Le secours ne connaît pas forcément le mode « thinking » : il reçoit
        # la même consigne, ignorée s'il ne la gère pas.
        response = self.fallback.chat(messages, **kwargs)
        response.fallback_used = True
        return response

    def stream(self, messages, **kwargs) -> Iterator[str]:
        started = False
        try:
            for piece in self.primary.stream(messages, **kwargs):
                started = True
                yield piece
            return
        except LLMUnavailableError as exc:
            if started:
                # Une partie de la réponse est déjà partie : reprendre ailleurs
                # produirait un texte incohérent. On signale la coupure.
                raise
            self._log_fallback(exc)
        yield from self.fallback.stream(messages, **kwargs)
