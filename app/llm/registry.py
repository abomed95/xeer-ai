"""Fournisseur LLM de chaque moteur, construit depuis la configuration.

Aucun appel réseau à la construction : un serveur vLLM absent ne bloque pas le
démarrage de l'application, il fait seulement échouer (ou basculer) l'appel.
"""
import threading

from app import config
from app.llm.provider import (
    CurrentProvider,
    FallbackProvider,
    LLMError,
    LLMProvider,
    OpenAICompatibleProvider,
)

PROVIDER_NAMES = ("current", "vllm")
_cache: dict[str, LLMProvider] = {}
_lock = threading.Lock()


def build_provider(name: str) -> LLMProvider:
    if name == "current":
        return CurrentProvider(api_key=config.OPENAI_API_KEY, model=config.OPENAI_MODEL,
                               timeout=config.OPENAI_TIMEOUT_SECONDS)
    if name == "vllm":
        return OpenAICompatibleProvider(
            base_url=config.VLLM_BASE_URL, model=config.VLLM_MODEL,
            api_key=config.VLLM_API_KEY, auth=config.VLLM_AUTH,
            max_tokens=config.VLLM_MAX_TOKENS, temperature=config.VLLM_TEMPERATURE,
            timeout=config.VLLM_TIMEOUT_SECONDS,
            thinking_supported=config.VLLM_THINKING_SUPPORTED,
        )
    raise LLMError(f"Fournisseur LLM inconnu : « {name} » (attendus : {', '.join(PROVIDER_NAMES)}).")


def _settings(engine: str) -> tuple[str, str]:
    if engine == "xeer":
        if config.LLM_PROVIDER_XEER != "current":
            raise LLMError(
                "LLM_PROVIDER_XEER ne peut valoir que « current » : le moteur Xeer appelle "
                "OpenAI depuis app/services/rag.py, qu'on ne modifie pas sans accord explicite."
            )
        return "current", ""
    if engine == "law":
        return config.LLM_PROVIDER_LAW, config.LLM_FALLBACK_LAW
    if engine == "comparison":
        return config.LLM_PROVIDER_COMPARISON, config.LLM_FALLBACK_COMPARISON
    if engine == "contracts":
        return config.LLM_PROVIDER_CONTRACTS, config.LLM_FALLBACK_CONTRACTS
    if engine == "drafting":
        return config.LLM_PROVIDER_DRAFTING, config.LLM_FALLBACK_DRAFTING
    raise LLMError(f"Moteur inconnu pour la couche LLM : « {engine} ».")


def get_provider(engine: str) -> LLMProvider:
    with _lock:
        if engine in _cache:
            return _cache[engine]
    primary_name, fallback_name = _settings(engine)
    provider = build_provider(primary_name)
    if fallback_name:
        if fallback_name == primary_name:
            raise LLMError(f"Le secours du moteur « {engine} » est identique au principal.")
        provider = FallbackProvider(provider, build_provider(fallback_name), engine=engine)
    with _lock:
        _cache.setdefault(engine, provider)
        return _cache[engine]


def thinking_for(engine: str) -> bool:
    """Mode « thinking » de Qwen : seulement pour la synthèse comparative, si activé."""
    return engine == "comparison" and config.LLM_THINKING_COMPARISON


def reset() -> None:
    with _lock:
        _cache.clear()
