"""Durcissement HTTP : en-têtes, CORS, révocation des jetons, IP cliente, journaux."""
import importlib
import json
import logging

from app import config
from app.logging_config import JsonFormatter
from app.ratelimit import client_ip_from_forwarded


class TestEnTetes:
    def test_en_tetes_de_securite_sur_les_pages_et_l_api(self, client):
        for chemin in ("/", "/api/health"):
            entetes = client.get(chemin).headers
            assert entetes["x-content-type-options"] == "nosniff"
            assert entetes["x-frame-options"] == "DENY"
            assert "frame-ancestors 'none'" in entetes["content-security-policy"]
            assert "max-age=" in entetes["strict-transport-security"]

    def test_reponses_de_l_api_jamais_mises_en_cache(self, client, user_token):
        assert client.get("/api/auth/me", headers=user_token).headers["cache-control"] == "no-store"

    def test_aucune_origine_tierce_autorisee_par_defaut(self, client):
        response = client.get("/api/health", headers={"Origin": "https://pirate.example"})
        assert "access-control-allow-origin" not in response.headers


class TestRevocationDesJetons:
    def test_changer_de_mot_de_passe_invalide_les_anciens_jetons(self, client, user_token):
        response = client.put("/api/auth/password", headers=user_token, json={
            "current_password": "MotDePasseClient2026",
            "new_password": "NouveauMotDePasse2026",
        })
        assert response.status_code == 200
        nouveau = {"Authorization": f"Bearer {response.json()['token']}"}

        # L'ancien jeton (volé, par exemple) ne vaut plus rien…
        assert client.get("/api/auth/me", headers=user_token).status_code == 401
        # …et l'appareil qui a fait le changement reste connecté.
        assert client.get("/api/auth/me", headers=nouveau).status_code == 200


class TestIpCliente:
    def test_l_adresse_fournie_par_le_client_est_ignoree(self):
        assert client_ip_from_forwarded("1.2.3.4, 203.0.113.9", 1) == "203.0.113.9"
        assert client_ip_from_forwarded("1.2.3.4, 203.0.113.9, 10.0.0.1", 2) == "203.0.113.9"
        assert client_ip_from_forwarded("203.0.113.9", 3) == "203.0.113.9"
        assert client_ip_from_forwarded("", 1) is None

    def test_changer_d_en_tete_ne_contourne_plus_la_limite_de_connexion(self, client, user_token):
        codes = []
        for n in range(12):
            response = client.post(
                "/api/auth/login",
                json={"email": "client@xeer.ai", "password": f"essai{n}"},
                # Partie gauche différente à chaque essai, comme le ferait un attaquant.
                headers={"X-Forwarded-For": f"10.9.8.{n}, 203.0.113.50"},
            )
            codes.append(response.status_code)
        assert 429 in codes


class TestJournaux:
    def test_une_ligne_json_avec_gravite_et_champs_supplementaires(self):
        record = logging.LogRecord("xeer.test", logging.WARNING, __file__, 1,
                                   "Quota %s", ("atteint",), None)
        record.user_id = 42
        entree = json.loads(JsonFormatter().format(record))

        assert entree["severity"] == "WARNING"
        assert entree["message"] == "Quota atteint"
        assert entree["user_id"] == 42
        assert entree["time"].endswith("+00:00")


class TestDisponibilite:
    """Sonde de démarrage Cloud Run : « prêt » seulement si une question peut aboutir."""

    def test_pret_en_demo(self, client):
        response = client.get("/api/health/ready")
        assert response.status_code == 200
        assert response.json() == {"ready": True, "database": "ok", "rag": "demo"}

    def test_pas_pret_tant_que_le_modele_charge(self, client, monkeypatch):
        from app.services import rag

        monkeypatch.setattr(config, "DEMO_MODE", False)
        monkeypatch.setattr(rag, "index_ready", lambda: True)
        monkeypatch.setattr(rag, "model_loaded", lambda: False)
        response = client.get("/api/health/ready")
        assert response.status_code == 503
        assert response.json()["rag"] == "chargement"

        monkeypatch.setattr(rag, "model_loaded", lambda: True)
        assert client.get("/api/health/ready").status_code == 200

    def test_pas_pret_sans_index_ou_apres_echec(self, client, monkeypatch):
        from app.services import rag

        monkeypatch.setattr(config, "DEMO_MODE", False)
        monkeypatch.setattr(rag, "index_ready", lambda: False)
        assert client.get("/api/health/ready").json()["rag"] == "index_absent"

        monkeypatch.setattr(rag, "index_ready", lambda: True)
        monkeypatch.setattr(rag, "_warm_error", "OSError")
        response = client.get("/api/health/ready")
        assert response.status_code == 503 and response.json()["rag"] == "echec"
        # Le nom de l'erreur reste dans le journal, pas dans la réponse publique.
        assert "OSError" not in response.text

    def test_pas_pret_si_la_base_est_injoignable(self, client, monkeypatch):
        import app.main as main

        def panne():
            raise ConnectionError("base coupée")

        monkeypatch.setattr(main, "get_db", panne)
        response = client.get("/api/health/ready")
        assert response.status_code == 503
        assert response.json()["database"] == "injoignable"
        assert "coupée" not in response.text


class TestSecretsAvecRetourALaLigne:
    """Secret Manager : `echo valeur | gcloud secrets create` ajoute un retour à la ligne final."""

    def test_cle_et_mot_de_passe_nettoyes(self, monkeypatch):
        monkeypatch.setenv("XEER_SECRET_KEY", "une-cle-aleatoire-suffisamment-longue-pour-passer\n")
        monkeypatch.setenv("XEER_ADMIN_PASSWORD", "MotDePasseAdminSolide2026\n")
        monkeypatch.setenv("XEER_DEMO_MODE", "1")
        module = importlib.reload(config)
        try:
            assert module.SECRET_KEY == "une-cle-aleatoire-suffisamment-longue-pour-passer"
            assert module.ADMIN_PASSWORD == "MotDePasseAdminSolide2026"
        finally:
            monkeypatch.undo()
            importlib.reload(config)

    def test_cle_vide_reste_la_valeur_par_defaut_refusee(self, monkeypatch):
        monkeypatch.setenv("XEER_SECRET_KEY", "  \n")
        monkeypatch.setenv("XEER_DEMO_MODE", "1")
        module = importlib.reload(config)
        try:
            # Une clé vide ne doit pas devenir une clé « valide » de zéro caractère.
            assert module.SECRET_KEY == module.DEFAULT_SECRET_KEY
        finally:
            monkeypatch.undo()
            importlib.reload(config)
