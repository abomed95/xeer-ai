"""Sélection du moteur à partir d'un nom EXPLICITE.

Aucune bascule automatique : un moteur inconnu ou indisponible lève une
erreur, jamais un repli silencieux sur un autre moteur.
"""
import logging

from app import config
from app.engines.base import (
    Engine,
    EngineIsolationError,
    EngineUnavailableError,
    UnknownEngineError,
)
from app.engines.xeer_engine import XeerEngine

log = logging.getLogger("xeer.engines")

# Moteurs prévus par la feuille de route, disponibles ou non.
KNOWN_ENGINES: dict[str, dict] = {
    "xeer": {"label": "Xeer Ciise", "languages": ["so", "fr", "ar", "en"]},
    "law": {"label": "Droit de Djibouti", "languages": ["fr", "en", "ar"]},
    "comparison": {"label": "Mode comparatif", "languages": ["fr", "en", "ar"]},
}


class Orchestrator:
    def __init__(self) -> None:
        self._engines: dict[str, Engine] = {}

    def register(self, engine: Engine) -> None:
        if engine.name not in KNOWN_ENGINES:
            raise UnknownEngineError(f"Moteur inconnu : « {engine.name} ».")
        for other in self._engines.values():
            if other.name == engine.name:
                continue
            shared = engine.collections & other.collections
            if shared:
                raise EngineIsolationError(
                    f"Les moteurs « {engine.name} » et « {other.name} » partageraient "
                    f"les collections {sorted(shared)}."
                )
        self._engines[engine.name] = engine

    def get(self, name: str) -> Engine:
        if name not in KNOWN_ENGINES:
            raise UnknownEngineError(f"Moteur inconnu : « {name} ».")
        engine = self._engines.get(name)
        if engine is None:
            raise EngineUnavailableError(
                f"Le moteur « {KNOWN_ENGINES[name]['label']} » n'est pas encore disponible."
            )
        return engine

    def describe(self) -> list[dict]:
        return [
            {
                "id": name,
                "label": info["label"],
                "languages": info["languages"],
                "available": name in self._engines,
            }
            for name, info in KNOWN_ENGINES.items()
        ]


def build_default() -> Orchestrator:
    orchestrator = Orchestrator()
    orchestrator.register(XeerEngine())
    if config.LAW_ENGINE_ENABLED:
        from app import database

        if database.IS_POSTGRES:
            from app.engines.law_engine import LawEngine

            law = LawEngine()
            orchestrator.register(law)
            # Mode comparatif : disponible dès que les deux moteurs le sont.
            from app.engines.comparison_engine import ComparisonEngine

            orchestrator.register(ComparisonEngine(orchestrator.get("xeer"), law))
        else:
            # Le corpus djibouti_law vit dans PostgreSQL (pgvector) : sans lui,
            # le moteur reste indisponible (501) plutôt que de répondre à vide.
            log.warning("LAW_ENGINE_ENABLED=1 sans PostgreSQL : moteur Droit non chargé")
    return orchestrator


orchestrator = build_default()
