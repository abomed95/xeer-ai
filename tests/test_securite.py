"""Tests de sécurité : signatures de webhook, limitation de débit, garde-fous.

Le test central est `test_webhook_non_signe_ne_peut_pas_activer_le_premium` : il
reproduit le contournement de paiement qui existait avant la vérification des
signatures — un client postait la référence obtenue à son checkout sur
l'endpoint de callback et obtenait Premium sans payer.
"""
import importlib
import json
import os

import pytest

from app import config, ratelimit
from app.services.payments import webhooks


def _checkout(client, entete) -> str:
    """Crée un paiement en attente et renvoie sa référence."""
    response = client.post("/api/billing/checkout",
                           json={"provider": "waafi", "phone": "+25277123456"},
                           headers=entete)
    assert response.status_code == 200, response.text
    return response.json()["reference"]


def _plan(client, entete) -> str:
    return client.get("/api/auth/me", headers=entete).json()["plan"]


class TestSignaturesDeWebhook:
    """Un callback non authentifié ne doit jamais activer un abonnement."""

    def test_webhook_non_signe_ne_peut_pas_activer_le_premium(
        self, client, user_token, monkeypatch
    ):
        # Un secret est configuré : la vérification est donc active.
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-partage-waafi")
        reference = _checkout(client, user_token)

        # Le client tente d'activer son abonnement lui-même, sans payer.
        response = client.post("/api/billing/webhook/waafi",
                               json={"reference": reference})
        assert response.status_code == 401, (
            "un callback sans signature doit être rejeté — sinon Premium gratuit"
        )
        assert _plan(client, user_token) == "free", "l'abonnement ne doit pas être activé"

    def test_signature_invalide_est_rejetee(self, client, user_token, monkeypatch):
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-partage-waafi")
        reference = _checkout(client, user_token)

        response = client.post("/api/billing/webhook/waafi",
                               json={"reference": reference},
                               headers={"x-waafi-signature": "0" * 64})
        assert response.status_code == 401
        assert _plan(client, user_token) == "free"

    def test_signature_valide_active_le_premium(self, client, user_token, monkeypatch):
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-partage-waafi")
        reference = _checkout(client, user_token)

        corps = json.dumps({"reference": reference, "status": "approved"}).encode()
        entetes = webhooks.sign("waafi", corps)
        response = client.post("/api/billing/webhook/waafi", content=corps,
                               headers={**entetes, "content-type": "application/json"})
        assert response.status_code == 200, response.text
        assert _plan(client, user_token) == "premium"

    def test_callback_rejoue_trop_tard_est_rejete(self, client, user_token, monkeypatch):
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-partage-waafi")
        monkeypatch.setattr(config, "WEBHOOK_TIMESTAMP_TOLERANCE", 300)
        reference = _checkout(client, user_token)

        corps = json.dumps({"reference": reference}).encode()
        # Signature authentique, mais horodatée d'il y a deux heures.
        entetes = webhooks.sign("waafi", corps, timestamp="1000000000")
        response = client.post("/api/billing/webhook/waafi", content=corps,
                               headers={**entetes, "content-type": "application/json"})
        assert response.status_code == 401
        assert _plan(client, user_token) == "free"

    def test_corps_modifie_apres_signature_est_rejete(self, client, user_token,
                                                      monkeypatch):
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-partage-waafi")
        reference = _checkout(client, user_token)

        # Signature calculée sur un corps, envoyée avec un autre.
        entetes = webhooks.sign("waafi", json.dumps({"reference": "AUTRE"}).encode())
        response = client.post("/api/billing/webhook/waafi",
                               content=json.dumps({"reference": reference}).encode(),
                               headers={**entetes, "content-type": "application/json"})
        assert response.status_code == 401
        assert _plan(client, user_token) == "free"

    def test_signature_stripe_valide_pour_les_cartes(self, client, user_token,
                                                     monkeypatch):
        monkeypatch.setattr(config, "CARD_WEBHOOK_SECRET", "secret-stripe")
        response = client.post("/api/billing/checkout",
                               json={"provider": "card", "card_number": "4242424242424242",
                                     "card_expiry": "12/30", "card_cvc": "123",
                                     "card_holder": "Client Test"},
                               headers=user_token)
        assert response.status_code == 200, response.text
        reference = response.json()["reference"]

        corps = json.dumps({
            "type": "payment_intent.succeeded",
            "data": {"object": {"amount_received": 1000, "currency": "usd",
                                "metadata": {"reference": reference}}},
        }).encode()
        entetes = webhooks.sign("card", corps)
        assert "stripe-signature" in entetes
        response = client.post("/api/billing/webhook/card", content=corps,
                               headers={**entetes, "content-type": "application/json"})
        assert response.status_code == 200, response.text
        assert _plan(client, user_token) == "premium"

    def test_mode_live_sans_secret_refuse_le_callback(self, client, user_token,
                                                     monkeypatch):
        """Mieux vaut refuser un vrai paiement que d'en accepter un faux."""
        monkeypatch.setattr(config, "PAYMENTS_MODE", "live")
        monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "")
        response = client.post("/api/billing/webhook/waafi",
                               json={"reference": "XEER-INEXISTANT"})
        assert response.status_code == 503

    def test_fournisseur_inconnu_est_refuse(self, client):
        response = client.post("/api/billing/webhook/inconnu",
                               json={"reference": "XEER-TEST"})
        assert response.status_code == 404


class TestLimitationDeDebit:
    def test_bruteforce_de_connexion_est_bloque(self, client, user_token):
        ratelimit.reset()
        codes = [
            client.post("/api/auth/login",
                        json={"email": "client@xeer.ai", "password": f"essai{n}"}
                        ).status_code
            for n in range(12)
        ]
        assert 429 in codes, "le bruteforce doit finir par être bloqué"
        assert codes.count(401) <= 10, "au plus 10 essais avant blocage"

    def test_reponse_429_indique_le_delai_d_attente(self, client, user_token):
        ratelimit.reset()
        derniere = None
        for _ in range(15):
            derniere = client.post("/api/auth/login",
                                   json={"email": "client@xeer.ai", "password": "x"})
            if derniere.status_code == 429:
                break
        assert derniere.status_code == 429
        assert "Retry-After" in derniere.headers

    def test_creation_de_comptes_en_masse_est_bloquee(self, client):
        ratelimit.reset()
        codes = [
            client.post("/api/auth/register", json={
                "email": f"masse{n}@xeer.ai", "password": "MotDePasse2026",
                "full_name": f"Masse {n}"}).status_code
            for n in range(8)
        ]
        assert 429 in codes

    def test_abus_de_questions_est_bloque(self, client, user_token):
        """Chaque question coûte des crédits OpenAI : le débit est plafonné."""
        ratelimit.reset()
        reference = _checkout(client, user_token)
        client.post("/api/billing/confirm", json={"reference": reference},
                    headers=user_token)  # Premium : plus de quota mensuel

        codes = [
            client.post("/api/chat/ask", json={"question": f"Spam {n}"},
                        headers=user_token).status_code
            for n in range(25)
        ]
        assert 429 in codes, "le débit doit être plafonné même sans quota mensuel"

    def test_limite_par_utilisateur_n_affecte_pas_les_autres(self, client, user_token):
        ratelimit.reset()
        for _ in range(12):
            client.post("/api/auth/login",
                        json={"email": "client@xeer.ai", "password": "x"})
        # Un autre utilisateur, déjà authentifié, garde l'accès à /ask.
        response = client.post("/api/chat/ask", json={"question": "Légitime"},
                               headers=user_token)
        assert response.status_code == 200, response.text


class TestGardeFousDeProduction:
    """Contrôles refusant une mise en production non sûre."""

    def _config_isolee(self, monkeypatch, **variables):
        for cle, valeur in variables.items():
            monkeypatch.setenv(cle, valeur)
        monkeypatch.setenv("XEER_DEMO_MODE", "0")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-fausse-cle-de-test")
        return importlib.reload(config)

    def test_secret_par_defaut_refuse_en_production(self, monkeypatch):
        module = self._config_isolee(monkeypatch,
                                     XEER_SECRET_KEY="change-me-in-production")
        with pytest.raises(RuntimeError, match="XEER_SECRET_KEY"):
            module.check_production_config()
        importlib.reload(config)

    def test_secret_trop_court_refuse_en_production(self, monkeypatch):
        module = self._config_isolee(monkeypatch, XEER_SECRET_KEY="trop-court")
        with pytest.raises(RuntimeError, match="trop courte"):
            module.check_production_config()
        importlib.reload(config)

    def test_mot_de_passe_admin_de_demo_refuse_en_production(self, monkeypatch):
        module = self._config_isolee(
            monkeypatch,
            XEER_SECRET_KEY="une-cle-aleatoire-suffisamment-longue-pour-passer",
            XEER_ADMIN_PASSWORD="xeer-demo-2026",
        )
        with pytest.raises(RuntimeError, match="démonstration"):
            module.check_production_config()
        importlib.reload(config)

    def test_configuration_saine_est_acceptee(self, monkeypatch):
        module = self._config_isolee(
            monkeypatch,
            XEER_SECRET_KEY="une-cle-aleatoire-suffisamment-longue-pour-passer",
            XEER_ADMIN_PASSWORD="MotDePasseAdminSolide2026",
            DATABASE_URL="postgresql://exemple/xeer",
            XEER_PAYMENTS_MODE="live",
        )
        assert module.check_production_config() == []
        importlib.reload(config)

    def test_stockage_non_persistant_est_signale(self, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        module = self._config_isolee(
            monkeypatch,
            XEER_SECRET_KEY="une-cle-aleatoire-suffisamment-longue-pour-passer",
            XEER_ADMIN_PASSWORD="MotDePasseAdminSolide2026",
        )
        avertissements = " ".join(module.check_production_config())
        assert "DATABASE_URL" in avertissements
        importlib.reload(config)

    def test_mode_demo_tolere_les_valeurs_par_defaut(self, monkeypatch):
        """Un déploiement de démonstration ne doit pas être bloqué."""
        monkeypatch.setenv("XEER_DEMO_MODE", "1")
        monkeypatch.setenv("XEER_SECRET_KEY", "change-me-in-production")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        module = importlib.reload(config)
        assert module.check_production_config()  # avertit sans lever
        importlib.reload(config)


class TestIsolationDesDonnees:
    def test_message_d_autrui_ne_peut_pas_etre_note(self, client, user_token):
        conversation = client.post("/api/chat/ask", json={"question": "Privée"},
                                   headers=user_token).json()["conversation_id"]
        messages = client.get(f"/api/chat/conversations/{conversation}",
                              headers=user_token).json()["messages"]
        identifiant = next(m["id"] for m in messages if m["role"] == "assistant")

        autre = client.post("/api/auth/register", json={
            "email": "curieux@xeer.ai", "password": "MotDePasse2026",
            "full_name": "Curieux"}).json()
        entete = {"Authorization": f"Bearer {autre['token']}"}
        response = client.post(f"/api/chat/messages/{identifiant}/feedback",
                               json={"rating": 1}, headers=entete)
        assert response.status_code == 404

    def test_conversation_d_autrui_ne_peut_pas_etre_supprimee(self, client, user_token):
        conversation = client.post("/api/chat/ask", json={"question": "Privée"},
                                   headers=user_token).json()["conversation_id"]
        autre = client.post("/api/auth/register", json={
            "email": "destructeur@xeer.ai", "password": "MotDePasse2026",
            "full_name": "Destructeur"}).json()
        entete = {"Authorization": f"Bearer {autre['token']}"}
        assert client.delete(f"/api/chat/conversations/{conversation}",
                             headers=entete).status_code == 404
        # La conversation du propriétaire est intacte.
        assert client.get(f"/api/chat/conversations/{conversation}",
                          headers=user_token).status_code == 200


class TestMotDePasseAdministrateur:
    """Le mot de passe de démonstration est public : jamais en production."""

    def _base_vierge(self):
        from app.database import get_db, init_db
        init_db()
        with get_db() as db:
            for table in ("messages", "conversations", "questions_log",
                          "payments", "org_leads", "users"):
                db.execute(f"DELETE FROM {table}")

    def test_repli_demo_n_utilise_pas_le_mot_de_passe_public(self, client, monkeypatch):
        """Sans clé OpenAI, l'app retombe en démo mais reste protégée."""
        from app import main
        from app.security import verify_password
        from app.services.accounts import get_user_by_email

        # Production sans clé OpenAI : DEMO_MODE actif par repli, mais pas voulu.
        monkeypatch.setattr(config, "DEMO_MODE", True)
        monkeypatch.setattr(config, "DEMO_MODE_EXPLICIT", False)
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
        self._base_vierge()

        main.seed_admin()

        admin = get_user_by_email(config.ADMIN_EMAIL)
        assert admin is not None
        assert not verify_password(config.DEMO_ADMIN_PASSWORD, admin["password_hash"]), (
            "le mot de passe de démonstration, public, ne doit jamais être semé "
            "dans une base de production"
        )

    def test_demo_explicite_utilise_le_mot_de_passe_de_demo(self, client, monkeypatch):
        """Un déploiement de démonstration garde des identifiants stables."""
        from app import main
        from app.security import verify_password
        from app.services.accounts import get_user_by_email

        monkeypatch.setattr(config, "DEMO_MODE", True)
        monkeypatch.setattr(config, "DEMO_MODE_EXPLICIT", True)
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
        self._base_vierge()

        main.seed_admin()

        admin = get_user_by_email(config.ADMIN_EMAIL)
        assert verify_password(config.DEMO_ADMIN_PASSWORD, admin["password_hash"])

    def test_mot_de_passe_genere_est_affiche(self, client, monkeypatch, capsys):
        """Un mot de passe généré non affiché rendrait l'admin inaccessible."""
        from app import main

        monkeypatch.setattr(config, "DEMO_MODE", True)
        monkeypatch.setattr(config, "DEMO_MODE_EXPLICIT", False)
        monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
        self._base_vierge()

        main.seed_admin()

        assert "Compte admin créé" in capsys.readouterr().out


class TestRepliDemoNonDemande:
    """Clé OpenAI absente : l'app répond en simulé, mais ne s'ouvre pas pour autant."""

    def test_cle_par_defaut_remplacee_par_une_cle_aleatoire(self, monkeypatch):
        monkeypatch.setenv("XEER_DEMO_MODE", "0")
        monkeypatch.setenv("XEER_SECRET_KEY", "change-me-in-production")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        module = importlib.reload(config)
        try:
            assert module.DEMO_MODE and not module.DEMO_MODE_EXPLICIT
            # La clé publique ne signe plus rien : un jeton forgé avec elle est refusé.
            assert module.SECRET_KEY != module.DEFAULT_SECRET_KEY
            assert len(module.SECRET_KEY) >= 32
            assert "aléatoire" in " ".join(module.check_production_config())
        finally:
            monkeypatch.undo()
            importlib.reload(config)

    def test_jeton_forge_avec_la_cle_publique_est_refuse(self, client, monkeypatch):
        import base64
        import hashlib
        import hmac as hmac_module
        import time

        charge = base64.urlsafe_b64encode(
            json.dumps({"uid": 1, "exp": int(time.time()) + 3600}).encode()
        ).rstrip(b"=").decode()
        signature = base64.urlsafe_b64encode(
            hmac_module.new(b"change-me-in-production", charge.encode(), hashlib.sha256).digest()
        ).rstrip(b"=").decode()

        response = client.get("/api/admin/stats",
                              headers={"Authorization": f"Bearer {charge}.{signature}"})
        assert response.status_code == 401

    def test_utilisateur_fantome_refuse_hors_demo_explicite(self, client, monkeypatch):
        from app.security import create_token

        monkeypatch.setattr(config, "DEMO_MODE", True)
        monkeypatch.setattr(config, "DEMO_MODE_EXPLICIT", False)
        response = client.get("/api/auth/me",
                              headers={"Authorization": f"Bearer {create_token(987654)}"})
        assert response.status_code == 401

    def test_confirmation_simulee_refusee_hors_demo(self, client, user_token, monkeypatch):
        reference = _checkout(client, user_token)
        monkeypatch.setattr(config, "SANDBOX_CONFIRM_ALLOWED", False)

        response = client.post("/api/billing/confirm", json={"reference": reference},
                               headers=user_token)
        assert response.status_code == 409
        assert _plan(client, user_token) == "free"
