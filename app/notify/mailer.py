"""Envoi SMTP générique (phase 18) : bibliothèque standard, aucun SDK de fournisseur.

Le fournisseur se choisit par configuration (SMTP_HOST, SMTP_PORT, SMTP_SECURITY,
SMTP_USERNAME, SMTP_PASSWORD). Connexion toujours chiffrée : STARTTLS (587) ou
SSL (465), certificat vérifié. Aucun envoi en clair n'est possible.
"""
from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from app import config

_EMAIL_RE = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]+$")


class MailError(Exception):
    """Échec d'envoi (configuration, réseau, refus du serveur)."""


def configured() -> tuple[bool, str | None]:
    """(prêt, raison) : la raison s'affiche aux administrateurs, jamais un secret."""
    if not config.EMAIL_ENABLED:
        return False, "Envoi d'emails désactivé (EMAIL_ENABLED=0)."
    missing = [name for name, value in (("SMTP_HOST", config.SMTP_HOST),
                                        ("EMAIL_FROM", config.EMAIL_FROM),
                                        ("PUBLIC_BASE_URL", config.PUBLIC_BASE_URL))
               if not value]
    if missing:
        return False, "Configuration email incomplète : " + ", ".join(missing) + "."
    if config.SMTP_SECURITY not in ("starttls", "ssl"):
        return False, "SMTP_SECURITY doit valoir « starttls » ou « ssl »."
    if not config.PUBLIC_BASE_URL.startswith("https://"):
        return False, "PUBLIC_BASE_URL doit commencer par https://."
    return True, None


def valid_address(address: str) -> bool:
    return bool(address) and len(address) <= 254 and bool(_EMAIL_RE.match(address))


def _header(value: str) -> str:
    # Injection d'en-têtes : aucun retour à la ligne dans un en-tête.
    return re.sub(r"[\r\n]+", " ", value).strip()


def build_message(to_email: str, subject: str, body: str) -> EmailMessage:
    if not valid_address(to_email):
        raise MailError("Adresse de destination invalide.")
    msg = EmailMessage()
    msg["From"] = _header(config.EMAIL_FROM)
    msg["To"] = _header(to_email)
    msg["Subject"] = _header(subject)[:200]
    msg["Date"] = formatdate(localtime=False)
    domain = parseaddr(config.EMAIL_FROM)[1].rpartition("@")[2] or None
    msg["Message-ID"] = make_msgid(domain=domain)
    if config.EMAIL_REPLY_TO:
        msg["Reply-To"] = _header(config.EMAIL_REPLY_TO)
    # Emails transactionnels : pas de réponse automatique en boucle.
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(body)
    return msg


def send(msg: EmailMessage) -> None:
    ready, reason = configured()
    if not ready:
        raise MailError(reason)
    context = ssl.create_default_context()
    try:
        if config.SMTP_SECURITY == "ssl":
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=context,
                                      timeout=config.SMTP_TIMEOUT_SECONDS)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT,
                                  timeout=config.SMTP_TIMEOUT_SECONDS)
        with server:
            if config.SMTP_SECURITY == "starttls":
                server.starttls(context=context)
            if config.SMTP_USERNAME:
                server.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        # Ni le mot de passe ni le contenu dans le message d'erreur.
        raise MailError(f"{type(exc).__name__} : {str(exc)[:200]}") from exc
