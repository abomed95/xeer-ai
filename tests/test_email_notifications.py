"""Phase 18 : notifications par email (SMTP générique, file d'envoi).

Aucun email réel : smtplib est remplacé par un faux serveur qui enregistre les
appels (STARTTLS, connexion, message).
"""
from __future__ import annotations

import smtplib

import pytest

from app import config
from app.database import get_db
from app.notify import mailer, outbox
from tests.test_organisations import _admin, _create_org, _register


class FakeSMTP:
    sent: list = []
    calls: list = []
    fail_with: Exception | None = None

    def __init__(self, host, port, timeout=None, context=None):
        FakeSMTP.calls.append(("connect", host, port, context is not None))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.calls.append(("starttls", context is not None))

    def login(self, user, password):
        FakeSMTP.calls.append(("login", user))

    def send_message(self, msg):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.calls, FakeSMTP.fail_with = [], [], None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    for name, value in {"EMAIL_ENABLED": True, "SMTP_HOST": "smtp.example.com",
                        "SMTP_PORT": 587, "SMTP_SECURITY": "starttls",
                        "SMTP_USERNAME": "compte", "SMTP_PASSWORD": "secret-de-test",
                        "EMAIL_FROM": "Xeer AI <no-reply@exemple.example.com>",
                        "PUBLIC_BASE_URL": "https://app.example.com"}.items():
        monkeypatch.setattr(config, name, value)
    return FakeSMTP


def _outbox():
    with get_db() as db:
        return [dict(r) for r in db.execute("SELECT * FROM email_outbox ORDER BY id").fetchall()]


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def test_desactive_par_defaut(client):
    assert config.EMAIL_ENABLED is False
    ready, reason = mailer.configured()
    assert not ready and "EMAIL_ENABLED=0" in reason
    admin = _admin(client)
    body = client.get("/api/admin/email", headers=admin).json()
    assert body["configured"] is False and body["recent"] == []
    assert client.post("/api/admin/email/test", headers=admin).status_code == 409
    # Invitation : rien en file, le lien reste affiché comme avant.
    org = _create_org(client, admin, "Org fictive", "futur@exemple.example.com")
    assert org["admin_invitation"]["email_queued"] is False
    assert org["admin_invitation"]["accept_path"].startswith("/app.html#invitation=")
    assert _outbox() == []


def test_configuration_incomplete_ou_non_chiffree(smtp, monkeypatch):
    assert mailer.configured() == (True, None)
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "http://app.example.com")
    assert "https://" in mailer.configured()[1]
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://app.example.com")
    monkeypatch.setattr(config, "SMTP_SECURITY", "none")
    assert not mailer.configured()[0]                       # pas d'envoi en clair
    monkeypatch.setattr(config, "SMTP_SECURITY", "starttls")
    monkeypatch.setattr(config, "SMTP_HOST", "")
    assert "SMTP_HOST" in mailer.configured()[1]


def test_message_sans_injection_d_en_tete(smtp):
    msg = mailer.build_message("a@exemple.example.com",
                               "Objet\r\nBcc: victime@exemple.example.com", "Corps")
    assert "\n" not in msg["Subject"] and msg["Bcc"] is None
    assert msg["Auto-Submitted"] == "auto-generated"
    for bad in ("pas-une-adresse", "a@b.test\nBcc: c@d.test", "a@b.test, c@d.test"):
        with pytest.raises(mailer.MailError):
            mailer.build_message(bad, "s", "b")


def test_envoi_chiffre_et_authentifie(smtp, monkeypatch):
    mailer.send(mailer.build_message("a@exemple.example.com", "s", "b"))
    assert smtp.calls == [("connect", "smtp.example.com", 587, False),
                          ("starttls", True), ("login", "compte")]
    smtp.calls.clear()
    monkeypatch.setattr(config, "SMTP_SECURITY", "ssl")
    monkeypatch.setattr(config, "SMTP_PORT", 465)
    mailer.send(mailer.build_message("a@exemple.example.com", "s", "b"))
    assert smtp.calls == [("connect", "smtp.example.com", 465, True), ("login", "compte")]


def test_erreur_smtp_sans_secret(smtp):
    smtp.fail_with = smtplib.SMTPAuthenticationError(535, b"bad credentials")
    with pytest.raises(mailer.MailError) as exc:
        mailer.send(mailer.build_message("a@exemple.example.com", "s", "b"))
    assert "secret-de-test" not in str(exc.value)


# --------------------------------------------------------------------------
# Invitations
# --------------------------------------------------------------------------
def test_invitation_envoyee_jeton_jamais_stocke(client, smtp):
    admin = _admin(client)
    org = _create_org(client, admin, "Cabinet fictif", "chef@exemple.example.com")
    inv = org["admin_invitation"]
    assert inv["email_queued"] is True
    token = inv["token"]
    assert len(smtp.sent) == 1
    msg = smtp.sent[0]
    assert msg["To"] == "chef@exemple.example.com" and "Cabinet fictif" in msg["Subject"]
    body = msg.get_content()
    assert f"https://app.example.com/app.html#invitation={token}" in body
    assert "Ne constitue pas un avis juridique" in body
    rows = _outbox()
    assert len(rows) == 1 and rows[0]["status"] == "sent" and rows[0]["body_stored"] == 0
    # Le jeton n'apparaît nulle part dans la file d'envoi.
    assert all(token not in str(v) for v in rows[0].values())

    # Invitation par l'org_admin : même chemin.
    chef = _register(client, "chef@exemple.example.com")
    assert client.post("/api/org/invitations/accept", headers=chef,
                       json={"token": token}).status_code == 200
    r = client.post("/api/org/invitations", headers=chef,
                    json={"email": "juriste@exemple.example.com", "role": "member"})
    assert r.status_code == 201 and r.json()["email_queued"] is True
    assert smtp.sent[-1]["To"] == "juriste@exemple.example.com"
    assert "membre" in smtp.sent[-1].get_content()


def test_invitation_echec_d_envoi_non_bloquant(client, smtp):
    smtp.fail_with = OSError("réseau injoignable")
    admin = _admin(client)
    org = _create_org(client, admin, "Banque fictive", "dg@exemple.example.com")
    assert org["admin_invitation"]["token"]            # le lien reste affiché
    row = _outbox()[0]
    assert row["status"] == "failed" and "réseau" in row["last_error"]
    # Jamais renvoyée (le contenu n'est pas conservé).
    smtp.fail_with = None
    assert outbox.drain()["sent"] == 0 and len(smtp.sent) == 0


# --------------------------------------------------------------------------
# File d'envoi et récapitulatif de veille
# --------------------------------------------------------------------------
def _user_id(client, headers):
    return client.get("/api/auth/me", headers=headers).json()["id"]


def test_recapitulatif_de_veille_consentement_et_regroupement(client, smtp):
    headers = _register(client, "veilleur@exemple.example.com")
    uid = _user_id(client, headers)
    with get_db() as db:
        outbox.queue_watch_alert(db, user_id=uid, line="- Code fictif, article 2 : modifié")
    assert _outbox() == []                                 # pas de consentement : rien
    outbox.set_watch_email(uid, True)
    with get_db() as db:
        outbox.queue_watch_alert(db, user_id=uid, line="- Code fictif, article 2 : modifié")
        outbox.queue_watch_alert(db, user_id=uid, line="- Code fictif, article 6 :\nabsent")
    rows = _outbox()
    assert len(rows) == 1 and rows[0]["subject"] == "Veille réglementaire : 2 alertes"
    assert "article 6 : absent" in rows[0]["body_text"]
    assert "https://app.example.com/watch.html" in rows[0]["body_text"]
    assert outbox.drain() == {"sent": 1, "failed": 0, "retry": 0, "skipped": 0,
                              "dry_run": False}
    assert smtp.sent[0]["To"] == "veilleur@exemple.example.com"
    assert _outbox()[0]["status"] == "sent"
    # Après l'envoi, une nouvelle alerte ouvre un nouveau récapitulatif.
    with get_db() as db:
        outbox.queue_watch_alert(db, user_id=uid, line="- Code fictif, article 3 : abrogé")
    assert len(_outbox()) == 2


def test_tentatives_puis_echec_definitif(client, smtp, monkeypatch):
    headers = _register(client, "r@exemple.example.com")
    uid = _user_id(client, headers)
    outbox.set_watch_email(uid, True)
    with get_db() as db:
        outbox.queue_watch_alert(db, user_id=uid, line="- alerte")
    smtp.fail_with = smtplib.SMTPServerDisconnected("coupé")
    monkeypatch.setattr(config, "EMAIL_MAX_ATTEMPTS", 2)
    assert outbox.drain()["retry"] == 1
    assert outbox.drain()["retry"] == 0                     # délai pas encore écoulé
    with get_db() as db:
        db.execute("UPDATE email_outbox SET last_attempt_at = '2000-01-01T00:00:00+00:00'")
    assert outbox.drain()["failed"] == 1
    row = _outbox()[0]
    assert row["status"] == "failed" and row["attempts"] == 2


def test_essai_a_blanc_et_cli(client, smtp, capsys):
    from app.notify import send

    headers = _register(client, "cli@exemple.example.com")
    uid = _user_id(client, headers)
    outbox.set_watch_email(uid, True)
    with get_db() as db:
        outbox.queue_watch_alert(db, user_id=uid, line="- alerte")
    assert send.main(["--dry-run", "--json"]) == 0
    assert '"skipped": 1' in capsys.readouterr().out and smtp.sent == []
    assert send.main([]) == 0 and len(smtp.sent) == 1


def test_cli_configuration_absente(client):
    from app.notify import send

    assert send.main([]) == 1


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def test_preference_de_veille(client, smtp, monkeypatch):
    headers = _register(client, "pref@exemple.example.com")
    # Veille coupée : l'option n'est pas proposée.
    assert client.put("/api/watch/email", headers=headers,
                      json={"watch_email": True}).status_code == 409
    from app.services import watch

    monkeypatch.setattr(watch, "available", lambda: (True, None))
    monkeypatch.setattr(watch, "unread_count", lambda uid: 0)
    st = client.get("/api/watch/status", headers=headers).json()
    assert st["email_available"] is True and st["watch_email"] is False
    r = client.put("/api/watch/email", headers=headers, json={"watch_email": True})
    assert r.status_code == 200 and r.json() == {"watch_email": True}
    assert client.get("/api/watch/status", headers=headers).json()["watch_email"] is True
    assert client.put("/api/watch/email", headers=headers,
                      json={"watch_email": False}).json() == {"watch_email": False}
    assert client.put("/api/watch/email", json={"watch_email": True}).status_code == 401


def test_routes_admin_email(client, smtp):
    admin = _admin(client)
    user = _register(client, "client@exemple.example.com")
    assert client.get("/api/admin/email", headers=user).status_code == 403
    assert client.post("/api/admin/email/test", headers=user).status_code == 403
    st = client.get("/api/admin/email", headers=admin).json()
    assert st["configured"] is True
    assert "secret-de-test" not in str(st) and "password" not in str(st).lower()
    r = client.post("/api/admin/email/test", headers=admin)
    assert r.status_code == 200 and smtp.sent[-1]["To"] == r.json()["sent_to"]
    smtp.fail_with = OSError("refus")
    assert client.post("/api/admin/email/test", headers=admin).status_code == 502
    recent = client.get("/api/admin/email", headers=admin).json()["recent"]
    assert [x["status"] for x in recent[:2]] == ["failed", "sent"]
    with get_db() as db:
        actions = [r["action"] for r in db.execute(
            "SELECT action FROM audit_logs WHERE action = 'email_test'").fetchall()]
    assert len(actions) == 2
