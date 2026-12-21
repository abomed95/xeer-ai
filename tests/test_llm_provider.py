"""Phase 2 : couche LLM interchangeable, testée contre un faux serveur vLLM."""
import logging

import pytest

from app.llm import gcp_auth, registry
from app.llm.provider import (
    CurrentProvider,
    FallbackProvider,
    LLMError,
    LLMUnavailableError,
    OpenAICompatibleProvider,
    _ThinkingFilter,
    strip_thinking,
)
from tests.fake_openai_server import FakeOpenAIServer

MESSAGES = [{"role": "user", "content": "Question ?"}]


@pytest.fixture
def server():
    with FakeOpenAIServer() as srv:
        yield srv


@pytest.fixture
def backup():
    with FakeOpenAIServer() as srv:
        srv.reply = "Réponse du secours."
        yield srv


def _vllm(server, **kwargs):
    kwargs.setdefault("model", "Qwen/Qwen3-8B")
    kwargs.setdefault("api_key", "cle-vllm")
    kwargs.setdefault("timeout", 1.0)
    return OpenAICompatibleProvider(base_url=server.base_url, **kwargs)


class TestOpenAICompatible:
    def test_reponse_et_parametres(self, server):
        response = _vllm(server, max_tokens=321, temperature=0.2).chat(MESSAGES)
        assert response.text == "Réponse de test."
        assert response.provider == "vllm" and response.model == "Qwen/Qwen3-8B"
        assert response.usage == {"prompt_tokens": 11, "completion_tokens": 7}
        req = server.requests[0]
        assert req["path"] == "/v1/chat/completions"
        assert req["body"]["model"] == "Qwen/Qwen3-8B"
        assert req["body"]["max_tokens"] == 321
        assert req["body"]["temperature"] == 0.2
        assert req["headers"]["authorization"] == "Bearer cle-vllm"

    def test_thinking_coupe_par_defaut(self, server):
        _vllm(server).chat(MESSAGES)
        assert server.requests[0]["body"]["chat_template_kwargs"] == {"enable_thinking": False}

    def test_thinking_activable(self, server):
        _vllm(server).chat(MESSAGES, thinking=True)
        assert server.requests[0]["body"]["chat_template_kwargs"] == {"enable_thinking": True}

    def test_modele_sans_thinking(self, server):
        _vllm(server, thinking_supported=False).chat(MESSAGES)
        assert "chat_template_kwargs" not in server.requests[0]["body"]

    def test_bloc_de_raisonnement_retire(self, server):
        server.reply = "<think>raisonnement interne</think>\nRéponse finale."
        assert _vllm(server).chat(MESSAGES).text == "Réponse finale."

    def test_flux(self, server):
        server.reply = "<think>caché</think>Texte visible en flux."
        pieces = list(_vllm(server).stream(MESSAGES))
        assert len(pieces) > 1
        assert "".join(pieces) == "Texte visible en flux."
        assert server.requests[0]["body"]["stream"] is True

    @pytest.mark.parametrize("mode", ["error500", "error429"])
    def test_panne_serveur_est_une_indisponibilite(self, server, mode):
        server.mode = mode
        with pytest.raises(LLMUnavailableError):
            _vllm(server).chat(MESSAGES)

    def test_delai_depasse_est_une_indisponibilite(self, server):
        server.mode, server.delay = "slow", 2.0
        with pytest.raises(LLMUnavailableError):
            _vllm(server, timeout=0.3).chat(MESSAGES)

    def test_serveur_injoignable(self):
        provider = OpenAICompatibleProvider(base_url="http://127.0.0.1:9/v1", model="m",
                                            timeout=0.5)
        with pytest.raises(LLMUnavailableError):
            provider.chat(MESSAGES)

    def test_requete_invalide_n_est_pas_une_panne(self, server):
        server.mode = "error400"
        with pytest.raises(LLMError) as info:
            _vllm(server).chat(MESSAGES)
        assert not isinstance(info.value, LLMUnavailableError)

    def test_url_obligatoire(self):
        with pytest.raises(LLMError):
            OpenAICompatibleProvider(base_url="", model="m")

    def test_mode_auth_inconnu(self, server):
        with pytest.raises(LLMError):
            _vllm(server, auth="magique")


class TestCloudRunPrive:
    def setup_method(self):
        gcp_auth.clear_cache()

    def test_jeton_google_dans_x_serverless_authorization(self, server):
        audiences = []

        def fetcher(audience):
            audiences.append(audience)
            return "jeton-google"

        provider = _vllm(server, auth="google_id_token", token_fetcher=fetcher)
        provider.chat(MESSAGES)
        headers = server.requests[0]["headers"]
        assert headers["x-serverless-authorization"] == "Bearer jeton-google"
        # La clé vLLM reste dans Authorization : les deux contrôles coexistent.
        assert headers["authorization"] == "Bearer cle-vllm"
        # Audience = URL racine du service, sans /v1.
        assert audiences == [server.base_url.removesuffix("/v1")]

    def test_jeton_mis_en_cache(self, server):
        calls = []

        def fetcher(audience):
            calls.append(audience)
            return "a.eyJleHAiOiA0MTAyNDQ0ODAwfQ.c"  # exp en 2100

        provider = _vllm(server, auth="google_id_token", token_fetcher=fetcher)
        provider.chat(MESSAGES)
        provider.chat(MESSAGES)
        assert len(calls) == 1

    def test_metadonnees_injoignables_declenchent_le_secours(self, server, backup):
        def fetcher(audience):
            raise OSError("métadonnées injoignables")

        primary = _vllm(server, auth="google_id_token", token_fetcher=fetcher)
        secours = _vllm(backup, name="secours")
        response = FallbackProvider(primary, secours, engine="law").chat(MESSAGES)
        assert response.fallback_used and response.text == "Réponse du secours."
        assert server.requests == []


class TestSecours:
    def test_bascule_journalisee(self, server, backup, caplog):
        server.mode = "error500"
        provider = FallbackProvider(_vllm(server), _vllm(backup, name="secours"), engine="law")
        with caplog.at_level(logging.WARNING, logger="xeer.llm"):
            response = provider.chat(MESSAGES)
        assert response.text == "Réponse du secours."
        assert response.fallback_used is True
        assert response.provider == "secours"
        records = [r for r in caplog.records if "Bascule" in r.getMessage()]
        assert len(records) == 1
        assert records[0].engine == "law" and records[0].primary == "vllm"

    def test_delai_depasse_bascule(self, server, backup):
        server.mode, server.delay = "slow", 2.0
        provider = FallbackProvider(_vllm(server, timeout=0.3), _vllm(backup, name="secours"),
                                    engine="law")
        assert provider.chat(MESSAGES).fallback_used

    def test_pas_de_bascule_sur_requete_invalide(self, server, backup):
        server.mode = "error400"
        provider = FallbackProvider(_vllm(server), _vllm(backup, name="secours"), engine="law")
        with pytest.raises(LLMError):
            provider.chat(MESSAGES)
        assert backup.requests == []

    def test_principal_disponible_pas_de_secours(self, server, backup):
        provider = FallbackProvider(_vllm(server), _vllm(backup, name="secours"), engine="law")
        assert provider.chat(MESSAGES).fallback_used is False
        assert backup.requests == []

    def test_flux_bascule_avant_le_premier_fragment(self, server, backup):
        server.mode = "error500"
        provider = FallbackProvider(_vllm(server), _vllm(backup, name="secours"), engine="law")
        assert "".join(provider.stream(MESSAGES)) == "Réponse du secours."


class TestFiltreThinking:
    def test_balises_coupees_entre_fragments(self):
        pieces = ["Avant <thi", "nk>secret", " encore</th", "ink> après"]
        assert "".join(_ThinkingFilter().feed_all(pieces)) == "Avant après"

    def test_bloc_non_referme_jete(self):
        assert strip_thinking("<think>tronqué sans fin") == ""
        assert "".join(_ThinkingFilter().feed_all(["Début <think>sans fin"])) == "Début "

    def test_texte_sans_balise(self):
        assert "".join(_ThinkingFilter().feed_all(["a <b> c", " < d"])) == "a <b> c < d"


class TestConfiguration:
    def setup_method(self):
        registry.reset()

    def teardown_method(self):
        registry.reset()

    def test_xeer_reste_sur_le_fournisseur_actuel(self):
        provider = registry.get_provider("xeer")
        assert isinstance(provider, CurrentProvider)
        assert provider.max_tokens == 500 and provider.temperature == 0.1

    def test_xeer_refuse_un_autre_fournisseur(self, monkeypatch):
        monkeypatch.setattr("app.config.LLM_PROVIDER_XEER", "vllm")
        with pytest.raises(LLMError):
            registry.get_provider("xeer")

    def test_droit_vllm_avec_secours(self, monkeypatch, server):
        monkeypatch.setattr("app.config.LLM_PROVIDER_LAW", "vllm")
        monkeypatch.setattr("app.config.LLM_FALLBACK_LAW", "current")
        monkeypatch.setattr("app.config.VLLM_BASE_URL", server.base_url)
        provider = registry.get_provider("law")
        assert isinstance(provider, FallbackProvider)
        assert isinstance(provider.primary, OpenAICompatibleProvider)
        assert isinstance(provider.fallback, CurrentProvider)

    def test_droit_sans_secours_par_defaut(self, monkeypatch, server):
        monkeypatch.setattr("app.config.LLM_FALLBACK_LAW", "")
        monkeypatch.setattr("app.config.VLLM_BASE_URL", server.base_url)
        assert isinstance(registry.get_provider("law"), OpenAICompatibleProvider)

    def test_fournisseur_inconnu(self, monkeypatch):
        monkeypatch.setattr("app.config.LLM_PROVIDER_LAW", "autre")
        with pytest.raises(LLMError):
            registry.get_provider("law")

    def test_secours_identique_refuse(self, monkeypatch, server):
        monkeypatch.setattr("app.config.VLLM_BASE_URL", server.base_url)
        monkeypatch.setattr("app.config.LLM_FALLBACK_LAW", "vllm")
        with pytest.raises(LLMError):
            registry.get_provider("law")

    def test_thinking_seulement_pour_le_comparatif(self, monkeypatch):
        assert registry.thinking_for("law") is False
        assert registry.thinking_for("comparison") is False
        monkeypatch.setattr("app.config.LLM_THINKING_COMPARISON", True)
        assert registry.thinking_for("comparison") is True
        assert registry.thinking_for("law") is False
