"""Non-régression du retrieval Xeer à travers le moteur (phase 1).

Compare les IDENTIFIANTS des passages renvoyés par XeerEngine.retrieve avec ceux
enregistrés sur main avant l'introduction des moteurs (fixture
tests/fixtures/xeer_regression.json). Le texte généré, non déterministe, n'est
pas comparé.

Exige le vrai modèle d'embeddings et l'index Chroma : ignoré automatiquement
sinon (cas de l'étape « tests » de Cloud Build, en mode démo). Pour le lancer :

    pip install -r requirements.txt && python scripts/build_vector_store.py
    pytest -m rag
"""
import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "xeer_regression.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))

pytestmark = pytest.mark.rag


def _rag_disponible() -> str | None:
    try:
        import chromadb  # noqa: F401
        import sentence_transformers  # noqa: F401
    except ImportError:
        return "dépendances RAG absentes (requirements.txt)"
    from app.services import rag
    if not rag.index_ready():
        return "index Chroma absent (python scripts/build_vector_store.py)"
    return None


@pytest.fixture(scope="module")
def engine():
    raison = _rag_disponible()
    if raison:
        pytest.skip(raison)
    from app import config
    from app.engines.xeer_engine import XeerEngine
    from app.services import rag

    # La recherche n'appelle pas OpenAI, mais le chargement du pipeline exige
    # une clé : une valeur factice suffit, aucune requête n'est envoyée.
    mp = pytest.MonkeyPatch()
    mp.setattr(config, "DEMO_MODE", False)
    if not config.OPENAI_API_KEY:
        mp.setattr(config, "OPENAI_API_KEY", "sk-factice-non-utilisee")
    rag.load_dependencies()
    yield XeerEngine()
    mp.undo()


def test_fixture_complete():
    assert len(CASES["cases"]) == 20
    assert all(case.get("expected_ids") for case in CASES["cases"])


@pytest.mark.parametrize("case", CASES["cases"], ids=[c["id"] for c in CASES["cases"]])
def test_memes_passages_qu_avant(engine, case):
    passages = engine.retrieve(case["question"], k=CASES["k"])
    assert [p.id for p in passages] == case["expected_ids"]
    assert all(p.collection == "xeer_chunks" for p in passages)
