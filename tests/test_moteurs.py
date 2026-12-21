"""Phase 1 : abstraction multi-moteurs, routes et isolation des moteurs."""
import pytest

from app.engines.base import (
    Engine,
    EngineAnswer,
    EngineIsolationError,
    EngineUnavailableError,
    UnknownEngineError,
    UserContext,
)
from app.engines.orchestrator import Orchestrator, orchestrator
from app.engines.xeer_engine import XeerEngine


def _ask(client, headers, path="/api/chat/ask", **body):
    body.setdefault("question", "Waa maxay doorka odayaasha?")
    return client.post(path, json=body, headers=headers)


class TestRoutes:
    def test_liste_des_moteurs(self, client):
        response = client.get("/api/engines")
        assert response.status_code == 200
        engines = {e["id"]: e for e in response.json()["engines"]}
        assert set(engines) == {"xeer", "law", "comparison"}
        assert engines["xeer"]["available"] is True
        # Pas encore livrés : annoncés indisponibles, jamais simulés.
        assert engines["law"]["available"] is False
        assert engines["comparison"]["available"] is False

    def test_route_historique_inchangee(self, client, user_token):
        """La PWA et l'APK appellent /api/chat/ask sans champ engine."""
        response = _ask(client, user_token)
        assert response.status_code == 200, response.text
        data = response.json()
        for key in ("conversation_id", "message_id", "question", "answer",
                    "sources", "questions_remaining"):
            assert key in data
        assert data["engine"] == "xeer"
        assert data["sources"] and data["sources"][0]["page"] == "1"

    def test_route_xeer_chat(self, client, user_token):
        response = _ask(client, user_token, path="/api/xeer/chat")
        assert response.status_code == 200, response.text
        conv_id = response.json()["conversation_id"]
        conv = client.get(f"/api/chat/conversations/{conv_id}", headers=user_token).json()
        assert conv["engine"] == "xeer"
        listing = client.get("/api/chat/conversations", headers=user_token).json()
        assert listing["conversations"][0]["engine"] == "xeer"

    def test_route_xeer_refuse_un_autre_moteur(self, client, user_token):
        response = _ask(client, user_token, path="/api/xeer/chat", engine="law")
        assert response.status_code == 400

    def test_authentification_requise(self, client):
        assert client.post("/api/xeer/chat", json={"question": "x"}).status_code == 401

    def test_moteur_indisponible_sans_bascule_ni_quota(self, client, user_token):
        """Un moteur non livré renvoie 501, ne répond pas à la place d'un autre
        et ne consomme pas de question."""
        avant = client.get("/api/auth/me", headers=user_token).json()["questions_used"]
        response = _ask(client, user_token, engine="law")
        assert response.status_code == 501
        apres = client.get("/api/auth/me", headers=user_token).json()["questions_used"]
        assert apres == avant

    def test_moteur_inconnu_refuse(self, client, user_token):
        assert _ask(client, user_token, engine="autre").status_code == 422

    def test_changer_de_moteur_impose_une_nouvelle_conversation(self, client, user_token):
        conv_id = _ask(client, user_token).json()["conversation_id"]
        from app.database import get_db
        with get_db() as db:
            db.execute("UPDATE conversations SET engine = 'law' WHERE id = ?", (conv_id,))
        response = _ask(client, user_token, conversation_id=conv_id)
        assert response.status_code == 409

    def test_debit_partage_entre_les_routes(self, client, user_token, monkeypatch):
        """Alterner /api/chat/ask et /api/xeer/chat ne double pas la limite."""
        from app import ratelimit
        monkeypatch.setattr(ratelimit.config, "RATE_LIMIT_ENABLED", True)
        monkeypatch.setattr("app.config.DAILY_QUESTION_CAP", 1000)
        from app.database import get_db
        with get_db() as db:
            db.execute("UPDATE users SET plan = 'premium' WHERE email = 'client@xeer.ai'")
        codes = [
            _ask(client, user_token, path=("/api/chat/ask", "/api/xeer/chat")[i % 2]).status_code
            for i in range(21)
        ]
        assert codes[:20] == [200] * 20
        assert codes[20] == 429


class _FakeEngine(Engine):
    name = "law"
    label = "Faux"
    supported_languages = ("fr",)

    def __init__(self, collections):
        self.collections = frozenset(collections)

    def retrieve(self, query, filters=None, k=5):
        self.check_filters(filters)
        return []

    def answer(self, query, history, user_ctx):
        return EngineAnswer(text="", citations=[], engine=self.name)


class TestIsolation:
    def test_xeer_ne_lit_que_xeer_chunks(self):
        assert XeerEngine().collections == frozenset({"xeer_chunks"})

    @pytest.mark.parametrize("collection", ["djibouti_law", "org_documents", ""])
    def test_xeer_refuse_une_autre_collection(self, collection):
        with pytest.raises(EngineIsolationError):
            XeerEngine().retrieve("question", filters={"collection": collection})

    def test_xeer_accepte_sa_collection(self):
        passages = XeerEngine().retrieve("question", filters={"collection": "xeer_chunks"})
        assert all(p.collection == "xeer_chunks" for p in passages)

    def test_filtre_inconnu_refuse(self):
        with pytest.raises(ValueError):
            XeerEngine().retrieve("question", filters={"organization_id": 3})

    def test_collection_chargee_par_le_pipeline_verifiee(self, monkeypatch):
        """Si le pipeline chargeait une autre collection, le moteur refuse."""
        from app.services import rag

        class _Collection:
            name = "djibouti_law"

        monkeypatch.setattr("app.config.DEMO_MODE", False)
        monkeypatch.setattr(rag, "_collection", _Collection())
        monkeypatch.setattr(rag, "search_xeer", lambda q, n_results=8: [])
        with pytest.raises(EngineIsolationError):
            XeerEngine().retrieve("question")

    def test_deux_moteurs_ne_partagent_pas_une_collection(self):
        orch = Orchestrator()
        orch.register(XeerEngine())
        with pytest.raises(EngineIsolationError):
            orch.register(_FakeEngine({"djibouti_law", "xeer_chunks"}))

    def test_moteur_distinct_accepte(self):
        orch = Orchestrator()
        orch.register(XeerEngine())
        orch.register(_FakeEngine({"djibouti_law"}))
        assert orch.get("law").collections == frozenset({"djibouti_law"})
        with pytest.raises(EngineIsolationError):
            orch.get("law").retrieve("q", filters={"collection": "xeer_chunks"})


class TestOrchestrateur:
    def test_selection_explicite(self):
        assert orchestrator.get("xeer").name == "xeer"

    def test_inconnu(self):
        with pytest.raises(UnknownEngineError):
            orchestrator.get("autre")

    def test_indisponible(self):
        with pytest.raises(EngineUnavailableError):
            orchestrator.get("law")

    def test_reponse_xeer_au_format_commun(self):
        answer = orchestrator.get("xeer").answer("question", [], UserContext(top_k=5))
        assert answer.engine == "xeer"
        assert answer.text
        assert answer.citations[0].collection == "xeer_chunks"
