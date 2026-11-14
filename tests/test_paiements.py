"""Tests du traitement des callbacks de paiement.

Une signature valide prouve l'émetteur, pas le succès du paiement : ces tests
vérifient qu'un abonnement n'est activé que par un paiement RÉUSSI, du BON
montant, et une seule fois.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import config
from app.database import get_db
from app.services.payments import webhooks


def _checkout(client, entete, provider="waafi"):
    corps = {"provider": provider}
    if provider == "waafi":
        corps["phone"] = "+25277123456"
    response = client.post("/api/billing/checkout", json=corps, headers=entete)
    assert response.status_code == 200, response.text
    return response.json()["reference"]


def _me(client, entete):
    return client.get("/api/auth/me", headers=entete).json()


def _callback(client, provider, payload):
    corps = json.dumps(payload).encode()
    entetes = webhooks.sign(provider, corps)
    return client.post(f"/api/billing/webhook/{provider}", content=corps,
                       headers={**entetes, "content-type": "application/json"})


def _statut_paiement(reference):
    with get_db() as db:
        return db.execute(
            "SELECT status FROM payments WHERE reference = ?", (reference,)
        ).fetchone()["status"]


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setattr(config, "WAAFI_WEBHOOK_SECRET", "secret-waafi")
    monkeypatch.setattr(config, "CACBANK_WEBHOOK_SECRET", "secret-cac")
    monkeypatch.setattr(config, "CARD_WEBHOOK_SECRET", "secret-carte")


class TestStatutDuPaiement:
    def test_paiement_echoue_signe_n_active_pas_le_premium(self, client, user_token):
        reference = _checkout(client, user_token)
        response = _callback(client, "waafi", {"reference": reference, "status": "failed"})

        assert response.status_code == 200
        assert response.json()["status"] == "failed"
        assert _me(client, user_token)["plan"] == "free"
        assert _statut_paiement(reference) == "failed"

    def test_callback_sans_statut_est_ignore(self, client, user_token):
        reference = _checkout(client, user_token)
        response = _callback(client, "waafi", {"reference": reference})

        assert response.json()["status"] == "ignored"
        assert _me(client, user_token)["plan"] == "free"
        assert _statut_paiement(reference) == "pending"

    def test_code_de_reponse_waafi(self, client, user_token):
        reference = _checkout(client, user_token)
        refuse = _callback(client, "waafi", {"responseCode": "5206",
                                             "params": {"referenceId": reference}})
        assert refuse.json()["status"] == "failed"
        assert _me(client, user_token)["plan"] == "free"

        reference = _checkout(client, user_token)
        accepte = _callback(client, "waafi", {
            "responseCode": "2001",
            "params": {"referenceId": reference, "state": "APPROVED", "txAmount": "10.00"},
        })
        assert accepte.json()["status"] == "completed"
        assert _me(client, user_token)["plan"] == "premium"

    @pytest.mark.parametrize("type_evenement", [
        "payment_intent.created", "payment_intent.processing",
        "payment_intent.payment_failed", "charge.refunded",
    ])
    def test_evenement_carte_autre_que_succes_n_active_rien(self, client, user_token,
                                                            type_evenement):
        reference = _checkout(client, user_token, "card")
        response = _callback(client, "card", {
            "type": type_evenement,
            "data": {"object": {"amount": 1000, "currency": "usd",
                                "metadata": {"reference": reference}}},
        })
        assert response.status_code == 200
        assert _me(client, user_token)["plan"] == "free"

    def test_reference_stripe_lue_dans_data_object(self, client, user_token):
        reference = _checkout(client, user_token, "card")
        response = _callback(client, "card", {
            "type": "payment_intent.succeeded",
            "data": {"object": {"amount_received": 1000, "currency": "usd",
                                "metadata": {"reference": reference}}},
        })
        assert response.json()["status"] == "completed"
        assert _me(client, user_token)["plan"] == "premium"


class TestMontant:
    def test_montant_insuffisant_n_active_pas_le_premium(self, client, user_token):
        reference = _checkout(client, user_token, "card")
        response = _callback(client, "card", {
            "type": "payment_intent.succeeded",
            "data": {"object": {"amount_received": 1, "currency": "usd",
                                "metadata": {"reference": reference}}},
        })
        assert response.json()["status"] == "ignored"
        assert _me(client, user_token)["plan"] == "free"

    def test_devise_inattendue_n_active_pas_le_premium(self, client, user_token):
        reference = _checkout(client, user_token, "cacbank")
        response = _callback(client, "cacbank", {
            "reference": reference, "status": "completed",
            "amount": "10.00", "currency": "DJF",
        })
        assert response.json()["status"] == "ignored"
        assert _me(client, user_token)["plan"] == "free"


class TestIdempotenceEtRenouvellement:
    def test_callback_rejoue_ne_prolonge_pas_deux_fois(self, client, user_token):
        reference = _checkout(client, user_token)
        payload = {"reference": reference, "status": "approved"}
        _callback(client, "waafi", payload)
        premiere = _me(client, user_token)["plan_expires_at"]
        _callback(client, "waafi", payload)

        assert _me(client, user_token)["plan_expires_at"] == premiere

    def test_renouvellement_prolonge_l_abonnement_en_cours(self, client, user_token):
        _callback(client, "waafi", {"reference": _checkout(client, user_token),
                                    "status": "approved"})
        premiere = datetime.fromisoformat(_me(client, user_token)["plan_expires_at"])

        _callback(client, "waafi", {"reference": _checkout(client, user_token),
                                    "status": "approved"})
        seconde = datetime.fromisoformat(_me(client, user_token)["plan_expires_at"])

        # Les jours déjà payés ne sont pas perdus : 30 jours s'ajoutent à l'échéance.
        assert seconde - premiere == timedelta(days=config.SUBSCRIPTION_DAYS)
        assert seconde > datetime.now(timezone.utc) + timedelta(days=55)


class TestFournisseurInjoignable:
    def test_panne_du_fournisseur_ne_fuit_pas_de_detail(self, client, user_token,
                                                        monkeypatch):
        from app.services.payments import waafi

        def panne(*args, **kwargs):
            raise ConnectionError("connexion refusée par 10.0.0.12:8443")

        monkeypatch.setattr(waafi, "initiate", panne)
        response = client.post("/api/billing/checkout",
                               json={"provider": "waafi", "phone": "+25277123456"},
                               headers=user_token)

        assert response.status_code == 502
        assert "10.0.0.12" not in response.text
