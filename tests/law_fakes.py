"""Doublures du moteur Droit : embedder déterministe, LLM scripté, corpus FICTIF.

Le corpus ci-dessous est INVENTÉ pour les tests (« Code fictif de test ») :
il ne reproduit aucun texte de loi djiboutien et ne doit jamais être indexé
ailleurs que dans une base de test jetable.
"""
import hashlib
import math
import re
import unicodedata

from app.llm.provider import LLMProvider, LLMResponse
from app.rag.embeddings import Embedder

DIM = 256


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return [w[:5] for w in re.findall(r"[a-z]{3,}", text)]


class FakeEmbedder(Embedder):
    """Sac de mots haché : deux textes qui partagent des mots sont proches."""

    model = "fake-bow-256"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        out = []
        for text in texts:
            vec = [0.0] * DIM
            for tok in _tokens(text):
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                vec[h % DIM] += 1.0
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            if norm == 1.0 and not any(vec):
                vec[0] = 1.0
            out.append([x / norm for x in vec])
        return out


class ScriptedProvider(LLMProvider):
    """Renvoie les réponses fournies, dans l'ordre ; garde les messages reçus."""

    name = "scripted"
    model = "scripted"
    max_tokens = 1024
    temperature = 0.0
    timeout = 1.0

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.calls: list[list[dict]] = []

    def chat(self, messages, *, max_tokens=None, temperature=None, timeout=None, thinking=False):
        self.calls.append(messages)
        return LLMResponse(text=self.answers.pop(0), provider=self.name, model=self.model)

    def stream(self, messages, **kwargs):
        yield self.chat(messages).text


FICTIONAL_PAGES = [
    (1, """CODE FICTIF DE TEST
Journal de test - page
TITRE PREMIER
DISPOSITIONS GÉNÉRALES
Article 1er : Le présent code fictif régit les relations de travail fictives
entre employeurs et salariés de test.
Article 2 - Le salarié fictif a droit à un congé annuel payé de trente jours
ouvrables par année de service effectif.
"""),
    (2, """Journal de test - page
CHAPITRE II
DU CONTRAT
Article 3. Le contrat de travail fictif est écrit. Il précise la durée de la
période d'essai, qui ne peut excéder trois mois.
Article 4 : La durée hebdomadaire fictive du travail est fixée à quarante heures.
(modifié par la loi fictive n° 99)
"""),
    (3, """Journal de test - page
Article 5 : Les dispositions fictives relatives aux primes de rendement sont
supprimées.
Article 6 : Le licenciement fictif doit être notifié par écrit et motivé.
"""),
]
