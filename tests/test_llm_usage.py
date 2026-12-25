"""Suivi des appels LLM (phase 16) : journal, attribution, tarifs saisis, estimation."""
from __future__ import annotations

import pytest

from app import config
from app.database import get_db
from app.llm import registry
from app.llm.provider import LLMError, LLMProvider, LLMResponse, LLMUnavailableError
from app.services import llm_usage
from tests.test_organisations import _admin, _create_org, _invite_and_join, _register


class TokenProvider(LLMProvider):
    name = "vllm"
    model = "qwen-test"
    max_tokens = 100
    temperature = 0.0
    timeout = 1.0

    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail

    def chat(self, messages, **kwargs):
        if self.fail:
            raise self.fail
        return LLMResponse(text="ok", provider=self.name, model=self.model,
                           usage={"prompt_tokens": 1200, "completion_tokens": 300})

    def stream(self, messages, **kwargs):
        yield "o"
        yield "k"


@pytest.fixture(autouse=True)
def _vllm_url(monkeypatch):
    # Aucun appel réseau : la construction du fournisseur exige seulement une URL.
    monkeypatch.setattr(config, "VLLM_BASE_URL", "http://127.0.0.1:9/v1")


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(config, "LLM_USAGE_ENABLED", True)
    registry.reset()
    yield
    registry.reset()


def _events():
    with get_db() as db:
        rows = db.execute("SELECT * FROM llm_usage_events ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def test_coupe_par_defaut_rien_n_est_ecrit_ni_enveloppe(client, monkeypatch):
    monkeypatch.setattr(config, "LLM_USAGE_ENABLED", False)
    registry.reset()
    assert not isinstance(registry.get_provider("law"), registry.MeteredProvider)
    llm_usage.record(engine="law", provider="vllm", model="m")
    assert _events() == []
    registry.reset()


def test_appel_enregistre_avec_attribution_sans_texte(client, enabled):
    metered = registry.MeteredProvider(TokenProvider(), "law")
    with llm_usage.attribute(7, 3):
        assert metered.chat([{"role": "user", "content": "QUESTION SECRÈTE"}]).text == "ok"
    (e,) = _events()
    assert (e["engine"], e["provider"], e["model"]) == ("law", "vllm", "qwen-test")
    assert (e["user_id"], e["organization_id"]) == (7, 3)
    assert (e["prompt_tokens"], e["completion_tokens"], e["status"]) == (1200, 300, "ok")
    assert e["duration_ms"] is not None
    assert "SECRÈTE" not in str(e)
    # Hors du bloc : plus d'attribution.
    metered.chat([])
    assert _events()[-1]["user_id"] is None


def test_erreurs_classees_et_relancees(client, enabled):
    with pytest.raises(LLMUnavailableError):
        registry.MeteredProvider(TokenProvider(LLMUnavailableError("délai")), "law").chat([])
    with pytest.raises(LLMError):
        registry.MeteredProvider(TokenProvider(LLMError("invalide")), "contracts").chat([])
    assert [e["status"] for e in _events()] == ["unavailable", "error"]


def test_flux_enregistre_sans_jetons(client, enabled):
    metered = registry.MeteredProvider(TokenProvider(), "comparison")
    assert "".join(metered.stream([])) == "ok"
    (e,) = _events()
    assert e["engine"] == "comparison" and e["prompt_tokens"] is None


def test_registry_enveloppe_quand_active(client, enabled):
    provider = registry.get_provider("law")
    assert isinstance(provider, registry.MeteredProvider)
    assert provider.name == provider.inner.name     # nom stocké par contracts / drafting inchangé


def test_ecriture_en_echec_ne_casse_pas_la_reponse(client, enabled, monkeypatch):
    def boom():
        raise RuntimeError("base indisponible")

    monkeypatch.setattr(llm_usage, "get_db", boom)
    assert registry.MeteredProvider(TokenProvider(), "law").chat([]).text == "ok"


def test_xeer_journalise_autour_du_pipeline_et_attribue(client, user_token, enabled,
                                                       monkeypatch):
    from app.services import rag

    monkeypatch.setattr(config, "DEMO_MODE", False)
    monkeypatch.setattr(rag, "answer_question", lambda q, k, h: ("Réponse.", []))
    r = client.post("/api/chat/ask", headers=user_token, json={"question": "Waa maxay xeer?"})
    assert r.status_code == 200, r.text
    (e,) = _events()
    me = client.get("/api/auth/me", headers=user_token).json()
    assert (e["engine"], e["provider"], e["model"]) == ("xeer", "current", config.OPENAI_MODEL)
    assert e["user_id"] == me["id"] and e["prompt_tokens"] is None


def test_mode_demo_aucun_appel_compte(client, user_token, enabled):
    assert client.post("/api/chat/ask", headers=user_token,
                       json={"question": "Waa maxay xeer?"}).status_code == 200
    assert _events() == []


def test_comparaison_copie_l_attribution_dans_les_threads(client, enabled):
    import contextvars
    from concurrent.futures import ThreadPoolExecutor

    seen = []
    with llm_usage.attribute(5, 9), ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(contextvars.copy_context().run, lambda: seen.append(llm_usage._actor.get())
                    ).result()
    assert seen == [(5, 9)]


# --------------------------------------------------------------------------
# Tarifs et estimation
# --------------------------------------------------------------------------
def _insert(day, engine="law", provider="vllm", model="qwen-test", prompt=1_000_000,
            completion=500_000, org=None, status="ok"):
    with get_db() as db:
        db.execute("INSERT INTO llm_usage_events (created_at, engine, provider, model, "
                   "organization_id, prompt_tokens, completion_tokens, status, fallback_used) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                   (f"{day}T10:00:00+00:00", engine, provider, model, org, prompt, completion,
                    status))


def _today(offset=0):
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(days=offset)).strftime("%Y-%m-%d")


def test_cout_non_estime_sans_tarif(client):
    _insert(_today())
    s = llm_usage.summary(30)
    assert s["total"]["calls"] == 1 and s["total"]["cost"] == {}
    assert s["total"]["cost_unestimated"] == 1


def test_cout_selon_le_tarif_en_vigueur_a_la_date(client):
    _insert(_today(5))
    _insert(_today(0))
    llm_usage.add_pricing(provider="vllm", model="qwen-test", currency="USD",
                          input_per_million=2, output_per_million=4, valid_from=_today(10),
                          actor="a")
    llm_usage.add_pricing(provider="vllm", model="qwen-test", currency="USD",
                          input_per_million=1, output_per_million=1, valid_from=_today(1),
                          actor="a")
    s = llm_usage.summary(30)
    # Il y a 5 jours : 1 M × 2 + 0,5 M × 4 = 4 ; aujourd'hui : 1 + 0,5 = 1,5.
    assert s["total"]["cost"] == {"USD": 5.5}
    by_day = {d["day"]: d["cost"] for d in s["by_day"]}
    assert by_day[_today(5)] == {"USD": 4.0} and by_day[_today(0)] == {"USD": 1.5}


def test_tarif_au_jeton_sans_jetons_reste_non_estime(client):
    _insert(_today(), engine="xeer", provider="current", model="gpt-x", prompt=None,
            completion=None)
    llm_usage.add_pricing(provider="current", model="gpt-x", currency="USD",
                          input_per_million=1, actor="a", valid_from=_today(3))
    assert llm_usage.summary(30)["total"]["cost_unestimated"] == 1
    llm_usage.add_pricing(provider="current", model="gpt-x", currency="EUR", per_call=0.01,
                          actor="a", valid_from=_today(1))
    assert llm_usage.summary(30)["total"]["cost"] == {"EUR": 0.01}


def test_erreurs_non_facturees_et_secours_impute_au_fournisseur_reel(client):
    _insert(_today(), status="unavailable")
    llm_usage.add_pricing(provider="vllm", model="qwen-test", currency="USD", per_call=1,
                          actor="a", valid_from=_today(2))
    s = llm_usage.summary(30)
    assert s["total"]["errors"] == 1 and s["total"]["cost"] == {}
    assert llm_usage._base_provider("vllm+secours:current") == "vllm"


@pytest.mark.parametrize("kwargs", [
    {"currency": "XOF", "per_call": 1},
    {"currency": "USD"},
    {"currency": "USD", "per_call": -1},
    {"currency": "USD", "per_call": 1, "valid_from": "24/12/2026"},
])
def test_tarif_invalide_refuse(client, kwargs):
    with pytest.raises(llm_usage.PricingError):
        llm_usage.add_pricing(provider="vllm", model="m", actor="a", **kwargs)


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def test_routes_admin(client, user_token):
    admin = _admin(client)
    assert client.get("/api/admin/llm-usage", headers=user_token).status_code == 403
    assert client.post("/api/admin/llm-pricing", headers=user_token,
                       json={"provider": "vllm", "model": "m", "currency": "USD",
                             "per_call": 1}).status_code == 403
    r = client.post("/api/admin/llm-pricing", headers=admin,
                    json={"provider": "vllm", "model": "m", "currency": "USD"})
    assert r.status_code == 400
    r = client.post("/api/admin/llm-pricing", headers=admin,
                    json={"provider": "vllm", "model": "m", "currency": "usd",
                          "input_per_million": 0.5, "note": "facture de test"})
    assert r.status_code == 201 and r.json()["currency"] == "USD"
    assert client.get("/api/admin/llm-pricing", headers=admin).json()["pricing"][0]["model"] == "m"
    data = client.get("/api/admin/llm-usage?days=7", headers=admin).json()
    assert data["enabled"] is False and data["days"] == 7 and data["total"]["calls"] == 0


def test_usage_de_l_organisation_reserve_a_l_org_admin_et_sans_cout(client):
    admin = _admin(client)
    org_admin = _register(client, "admin@alpha.example.com")
    org = _create_org(client, admin, "Cabinet Alpha (fictif)", "admin@alpha.example.com")
    member = _invite_and_join(client, org_admin, "membre@alpha.example.com", "member")
    _insert(_today(), org=org["id"])
    _insert(_today(), org=org["id"] + 999)          # autre organisation : jamais visible
    assert client.get("/api/org/usage", headers=member).status_code == 403
    data = client.get("/api/org/usage", headers=org_admin).json()
    assert data["total"]["calls"] == 1
    assert "cost" not in data["total"] and "by_organization" not in data
    assert "by_model" not in data
