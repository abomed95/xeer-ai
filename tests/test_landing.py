"""Phase 11 : page d'accueil et vue publique /api/public/overview.

Backlog : « Refonte de la landing page : […] sans clients, chiffres ni témoignages
inventés ». Les chiffres affichés viennent de l'API (comptés à la source) ; la page
n'en contient aucun en dur, hormis les tarifs existants (inchangés).
"""
import re
from pathlib import Path

import pytest

from app import config, database
from app.routers import public
from tests.law_fakes import FakeEmbedder
from tests.test_law_engine import _engine, _ingest, law_db  # noqa: F401  (fixture)

INDEX = Path(__file__).resolve().parents[1] / "frontend" / "index.html"
pg = pytest.mark.skipif(not database.IS_POSTGRES, reason="PostgreSQL + pgvector requis")


@pytest.fixture(autouse=True)
def _no_cache():
    public._cache.update(at=0.0, data=None)
    yield
    public._cache.update(at=0.0, data=None)


def _html() -> str:
    return INDEX.read_text(encoding="utf-8")


def _visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", html)


# --- Vue publique ---------------------------------------------------------------------

def test_overview_par_defaut(client):
    r = client.get("/api/public/overview")
    assert r.status_code == 200
    assert "max-age" in r.headers["cache-control"]
    data = r.json()
    assert data["xeer"]["available"] is True
    assert data["xeer"]["languages"] == ["so", "ar", "fr", "en"]
    # Moteur Droit désactivé par défaut : rien d'annoncé, aucun volume.
    assert data["law"] == {"available": False, "documents": None, "articles": None,
                           "last_published": None, "languages": ["fr", "en", "ar"]}
    assert data["comparison"]["available"] is False
    assert not data["features"]["document_generation"]
    assert not data["features"]["regulatory_watch"]
    assert data["plans"] == {"free_quota": config.PLANS["free"]["quota"],
                             "premium_price_usd": config.PREMIUM_PRICE_USD}


def test_overview_compte_les_pages_a_la_source(client, tmp_path, monkeypatch):
    for i in (1, 2, 3):
        (tmp_path / f"page_{i:03d}.txt").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignoré", encoding="utf-8")
    monkeypatch.setattr(config, "XEER_PAGES_DIR", tmp_path)
    assert client.get("/api/public/overview").json()["xeer"]["pages"] == 3
    # Dossier absent : valeur inconnue (null), jamais un chiffre par défaut.
    public._cache.update(at=0.0, data=None)
    monkeypatch.setattr(config, "XEER_PAGES_DIR", tmp_path / "absent")
    assert client.get("/api/public/overview").json()["xeer"]["pages"] is None


def test_overview_sans_donnee_personnelle(client, user_token):
    text = client.get("/api/public/overview").text.lower()
    for word in ("email", "organization_id", "user", "@"):
        assert word not in text


def test_overview_mis_en_cache(client, monkeypatch):
    client.get("/api/public/overview")
    calls = []
    monkeypatch.setattr(public, "overview", lambda: calls.append(1) or {})
    client.get("/api/public/overview")
    assert calls == []


@pg
def test_overview_moteur_droit_active(law_db, client, monkeypatch):
    from app.engines import orchestrator as orch_module
    from app.engines.orchestrator import Orchestrator
    from app.engines.xeer_engine import XeerEngine

    _ingest(FakeEmbedder())
    _ingest(FakeEmbedder(), document_id="brouillon", title="Brouillon", publish=False,
            checksum="b" * 64)
    orch = Orchestrator()
    orch.register(XeerEngine())
    orch.register(_engine("ok"))
    monkeypatch.setattr(orch_module, "orchestrator", orch)
    law = client.get("/api/public/overview").json()["law"]
    assert law["available"] is True
    # Seules les versions PUBLIÉES du corpus public comptent (pas le brouillon).
    assert law["documents"] == 1
    with database.get_db() as db:
        expected = db.execute(
            "SELECT count(DISTINCT article_number) AS n FROM legal_articles "
            "WHERE validation_status = 'published' AND article_number IS NOT NULL").fetchone()["n"]
    assert law["articles"] == expected and expected > 0
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", law["last_published"])


# --- Page d'accueil (contenu statique) ------------------------------------------------

def test_aucun_chiffre_invente_en_dur():
    text = _visible_text(_html())
    # Les anciens chiffres saisis à la main (et le « 100 % ») ont disparu.
    for figure in ("131", "173", "100 %", "100%"):
        assert figure not in text
    assert 'class="stats' not in _html()
    # Pas de témoignages, de clients revendiqués ni de délai promis non vérifié.
    for claim in ("témoign", "nos clients", "ils nous font confiance", "24 h",
                  "le plus populaire", "partenaire"):
        assert claim not in text.lower()


def test_aucune_mention_de_conformite_ou_certification():
    text = _visible_text(_html()).lower()
    for word in ("conforme", "certifi", "sécurisé niveau", "paiements sécurisés",
                 "ohada", "garanti"):
        assert word not in text


def test_mentions_obligatoires_et_coutume_distincte():
    html = _html()
    assert "Outil d'aide à la recherche. Ne constitue pas un avis juridique." in html
    assert "n'est pas présenté comme une loi de l'État" in html
    assert "jamais fusionnés" in html or "jamais mélangés" in html


def test_tarifs_et_paiements_inchanges():
    text = _visible_text(_html())
    for item in ("0 $", "Questions illimitées", "Sur devis", "Mémoire de conversation",
                 "Support prioritaire", "Tarif négocié selon vos besoins"):
        assert item in text
    assert re.search(r'data-plan="premium_price_usd">10</span>\s*\$', _html())
    for provider in ("Waafi", "CAC Bank", "VISA", "MasterCard"):
        assert provider in text
    assert "https://github.com/abomed95/xeer-ai/releases" in _html()
    assert 'id="org-form"' in _html() and "/api/billing/org-lead" in _html()


def test_fonctions_non_confirmees_masquees_par_defaut():
    html = _html()
    features = set(re.findall(r'data-feature="([a-z_]+)"', html))
    assert features == {"law", "comparison", "org_documents", "contract_analysis",
                        "document_generation", "workspaces", "regulatory_watch"}
    for tag in re.findall(r"<[^>]*data-feature=[^>]*>", html):
        assert " hidden" in tag, tag
    # Les drapeaux correspondent aux clés renvoyées par l'API.
    data_keys = set(public.overview()["features"]) | {"law", "comparison"}
    assert features <= data_keys
