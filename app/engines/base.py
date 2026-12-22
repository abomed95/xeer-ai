"""Interface commune des moteurs de réponse."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class EngineError(Exception):
    """Erreur générique d'un moteur."""


class EngineIsolationError(EngineError):
    """Un moteur a tenté de lire une collection qui n'est pas la sienne."""


class UnknownEngineError(EngineError):
    """Nom de moteur inconnu."""


class EngineUnavailableError(EngineError):
    """Moteur prévu mais pas encore disponible."""


@dataclass(frozen=True)
class Passage:
    """Passage récupéré dans le corpus d'un moteur."""

    id: str
    text: str
    source_ref: str                    # page (Xeer), article (droit)…
    metadata: dict[str, Any]
    score: float                       # score de pertinence propre au moteur
    collection: str                    # collection d'origine (contrôle d'isolation)
    distance: float | None = None      # distance vectorielle brute, si disponible


@dataclass
class EngineAnswer:
    text: str
    citations: list[Passage]
    engine: str
    warnings: list[str] = field(default_factory=list)
    # Appels LLM réellement effectués, quand le moteur les compte (mode
    # comparatif) : sert à ajuster le poids réservé dans le quota.
    llm_calls: int | None = None
    # Mode comparatif : un bloc par analyse (engine, title, text, citations).
    blocks: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class UserContext:
    """Ce que le moteur peut savoir de l'utilisateur. Rempli côté serveur."""

    user_id: int | None = None
    top_k: int = 5
    organization_id: int | None = None
    # Phase 6 : « inclure les documents de mon organisation » (moteur Droit
    # seulement). organization_id vient TOUJOURS de l'appartenance lue en base
    # par chat_flow, jamais d'un paramètre client.
    include_org_documents: bool = False
    # Phase 9 : espace (préréglage) de l'organisation, lu en base par chat_flow ;
    # workspace_filter = appliquer le filtre de domaines de l'espace (moteur Droit).
    workspace: str = "general"
    workspace_filter: bool = True


class Engine(ABC):
    """Un moteur RAG : il récupère des passages puis génère une réponse.

    `collections` est la liste FERMÉE des collections que le moteur a le droit
    de lire. Toute tentative d'en lire une autre lève EngineIsolationError.
    """

    name: str
    label: str
    supported_languages: tuple[str, ...]
    collections: frozenset[str]
    # Clés de filtre acceptées par retrieve() ; toute autre est refusée plutôt
    # qu'ignorée en silence.
    supported_filters: frozenset[str] = frozenset({"collection"})
    # Poids réservé dans le quota pour une question (appels LLM prévus).
    llm_calls: int = 1

    def check_collection(self, collection: str) -> None:
        if collection not in self.collections:
            raise EngineIsolationError(
                f"Le moteur « {self.name} » ne peut pas lire la collection "
                f"« {collection} » (autorisées : {sorted(self.collections)})."
            )

    def check_filters(self, filters: dict[str, Any] | None) -> None:
        if not filters:
            return
        unknown = set(filters) - self.supported_filters
        if unknown:
            raise ValueError(
                f"Filtres non pris en charge par le moteur « {self.name} » : {sorted(unknown)}"
            )
        if "collection" in filters:
            self.check_collection(filters["collection"])

    @abstractmethod
    def retrieve(self, query: str, filters: dict[str, Any] | None = None,
                 k: int = 5) -> list[Passage]:
        """Passages du corpus du moteur, les plus pertinents d'abord."""

    @abstractmethod
    def answer(self, query: str, history: list[dict[str, str]],
               user_ctx: UserContext) -> EngineAnswer:
        """Réponse générée à partir des passages du moteur, et eux seuls."""
