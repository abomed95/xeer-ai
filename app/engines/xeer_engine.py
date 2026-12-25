"""Moteur Xeer Ciise : ADAPTATEUR autour du pipeline existant.

Ce module n'implémente aucune logique de recherche ni de génération : il
appelle `app.services.rag` tel quel (retrieval, embeddings, prompt, collection
ChromaDB inchangés) et convertit ses résultats dans le format commun.
"""
from typing import Any

from app import config
from app.engines.base import Engine, EngineAnswer, EngineIsolationError, Passage, UserContext
from app.services import rag


def _n_results(k: int) -> int:
    # Même règle que rag.answer_question : au moins 8 voisins, car le filtre
    # de bruit en écarte une partie, au plus 10.
    return max(min(k, 10), 8)


class XeerEngine(Engine):
    name = "xeer"
    label = "Xeer Ciise"
    supported_languages = ("so", "fr", "ar", "en")
    collection = config.COLLECTION_NAME  # « xeer_chunks »
    collections = frozenset({config.COLLECTION_NAME})

    def _check_live_collection(self) -> None:
        """Vérifie que la collection chargée par le pipeline est bien la sienne."""
        loaded = getattr(rag, "_collection", None)
        name = getattr(loaded, "name", None)
        if name is not None:
            if name not in self.collections:
                raise EngineIsolationError(
                    f"Le pipeline Xeer a chargé la collection « {name} », "
                    f"attendue : « {self.collection} »."
                )

    def _to_passage(self, result: dict[str, Any]) -> Passage:
        meta = dict(result.get("meta") or {})
        return Passage(
            id=str(result["id"]),
            text=result["doc"],
            source_ref=str(meta.get("page", "")),
            metadata=meta,
            score=result.get("score", 0),
            collection=self.collection,
            distance=result.get("dist"),
        )

    def retrieve(self, query: str, filters: dict[str, Any] | None = None,
                 k: int = 5) -> list[Passage]:
        self.check_filters(filters)
        if config.DEMO_MODE:
            _, results = rag.demo_answer(query)
        else:
            results = rag.search_xeer(query, n_results=_n_results(k))
            self._check_live_collection()
        return [self._to_passage(r) for r in results]

    def answer(self, query: str, history: list[dict[str, str]],
               user_ctx: UserContext) -> EngineAnswer:
        if config.DEMO_MODE:
            text, results = rag.answer_question(query, user_ctx.top_k, history)
        else:
            # Suivi d'usage (phase 16) AUTOUR du pipeline, inchangé : rag.py ne
            # renvoie pas les jetons d'OpenAI, ils restent inconnus (NULL).
            from app.services import llm_usage

            with llm_usage.timed("xeer", "current", config.OPENAI_MODEL):
                text, results = rag.answer_question(query, user_ctx.top_k, history)
        if not config.DEMO_MODE:
            self._check_live_collection()
        return EngineAnswer(
            text=text,
            citations=[self._to_passage(r) for r in results],
            engine=self.name,
        )
