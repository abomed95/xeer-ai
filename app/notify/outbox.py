"""File d'envoi des emails (phase 18).

- Un email = une ligne de `email_outbox`, écrite dans la transaction qui le
  déclenche, puis envoyée HORS de cette transaction (drain). Une panne SMTP ne
  bloque donc jamais une publication, une invitation ni une alerte.
- Invitation : le lien contient un jeton secret dont seul le hachage est stocké.
  L'email part tout de suite, depuis la mémoire ; la ligne garde un corps masqué
  (body_stored = 0) et ne peut pas être renvoyée. En cas d'échec, l'org_admin
  dispose toujours du lien affiché une seule fois.
- Alertes de veille : uniquement pour les comptes qui l'ont demandé (désactivé par
  défaut). Un seul email en attente par compte : les alertes s'y ajoutent
  (récapitulatif), pour ne pas envoyer un email par article.
- Tentatives : jusqu'à EMAIL_MAX_ATTEMPTS, avec un délai croissant entre deux.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app import config
from app.database import get_db, utcnow
from app.notify import mailer

log = logging.getLogger("xeer.email")

MASKED_BODY = "[Contenu non conservé : il contenait un lien d'invitation secret.]"
DISCLAIMER = "Outil d'aide à la recherche. Ne constitue pas un avis juridique."
MAX_DIGEST_LINES = 50
TEMPLATES = ("invitation", "watch_digest", "test")
ROLE_FR = {"org_admin": "administrateur", "legal_editor": "éditeur juridique",
           "member": "membre", "read_only": "lecture seule"}


def _ready() -> bool:
    return mailer.configured()[0]


def _insert(db, *, template: str, to_email: str, subject: str, body: str, stored: bool = True,
            user_id: int | None = None, related_type: str | None = None,
            related_id=None, status: str = "pending") -> int:
    cur = db.execute(
        "INSERT INTO email_outbox (created_at, template, to_email, subject, body_text, "
        "body_stored, status, user_id, related_type, related_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (utcnow(), template, to_email.strip().lower(), subject[:200],
         body if stored else MASKED_BODY, 1 if stored else 0, status, user_id, related_type,
         None if related_id is None else str(related_id)))
    return cur.lastrowid


def _mark(row_id: int, *, ok: bool, error: str | None = None, final: bool = False) -> None:
    with get_db() as db:
        if ok:
            db.execute("UPDATE email_outbox SET status = 'sent', sent_at = ?, last_error = NULL "
                       "WHERE id = ?", (utcnow(), row_id))
        else:
            db.execute("UPDATE email_outbox SET status = ?, last_error = ? WHERE id = ?",
                       ("failed" if final else "pending", (error or "")[:300], row_id))


# --------------------------------------------------------------------------
# Invitations (envoi immédiat, corps jamais conservé)
# --------------------------------------------------------------------------
def invitation_message(*, organization: str, role: str, token: str, expires_at: str) -> tuple:
    link = f"{config.PUBLIC_BASE_URL}/app.html#invitation={token}"
    day = (expires_at or "")[:10]
    subject = f"Invitation à rejoindre {organization} sur Xeer AI"
    body = (f"Bonjour,\n\nVous êtes invité(e) à rejoindre l'espace « {organization} » sur Xeer AI, "
            f"avec le rôle : {ROLE_FR.get(role, role)}.\n\n"
            f"Pour accepter, connectez-vous (ou créez un compte) avec cette adresse email, puis "
            f"ouvrez ce lien :\n{link}\n\n"
            f"Le lien est personnel et expire le {day}. Ne le transférez pas.\n"
            f"Si vous n'attendiez pas cette invitation, ignorez simplement ce message.\n\n"
            f"— Xeer AI (message automatique, merci de ne pas y répondre)\n{DISCLAIMER}\n")
    return subject, body


def queue_invitation(*, invitation: dict, organization: str, token: str) -> int | None:
    """Prépare l'email d'invitation ; renvoie l'id de ligne à envoyer (send_invitation)."""
    if not _ready():
        return None
    subject, _ = invitation_message(organization=organization, role=invitation["role"],
                                    token="", expires_at=invitation["expires_at"])
    try:
        with get_db() as db:
            return _insert(db, template="invitation", to_email=invitation["email"],
                           subject=subject, body="", stored=False, status="sending",
                           related_type="invitation", related_id=invitation["id"])
    except Exception:  # noqa: BLE001 — l'invitation existe, le lien reste affiché
        log.warning("Email d'invitation non mis en file", exc_info=True)
        return None


def send_invitation(row_id: int, *, invitation: dict, organization: str, token: str) -> None:
    """Tâche de fond : envoie depuis la mémoire (le jeton n'est jamais écrit en base)."""
    subject, body = invitation_message(organization=organization, role=invitation["role"],
                                       token=token, expires_at=invitation["expires_at"])
    with get_db() as db:
        db.execute("UPDATE email_outbox SET attempts = attempts + 1, last_attempt_at = ? "
                   "WHERE id = ?", (utcnow(), row_id))
    try:
        mailer.send(mailer.build_message(invitation["email"], subject, body))
    except mailer.MailError as exc:
        log.warning("Email d'invitation non envoyé", extra={"outbox_id": row_id})
        _mark(row_id, ok=False, error=str(exc), final=True)   # jamais renvoyable
        return
    _mark(row_id, ok=True)


# --------------------------------------------------------------------------
# Veille réglementaire (récapitulatif, consentement requis)
# --------------------------------------------------------------------------
def watch_email_enabled(user_id: int) -> bool:
    with get_db() as db:
        row = db.execute("SELECT watch_email FROM user_notification_settings WHERE user_id = ?",
                         (user_id,)).fetchone()
    return bool(row and row["watch_email"])


def set_watch_email(user_id: int, enabled: bool) -> bool:
    with get_db() as db:
        exists = db.execute("SELECT 1 FROM user_notification_settings WHERE user_id = ?",
                            (user_id,)).fetchone()
        if exists:
            db.execute("UPDATE user_notification_settings SET watch_email = ?, updated_at = ? "
                       "WHERE user_id = ?", (1 if enabled else 0, utcnow(), user_id))
        else:
            # RETURNING explicite : la table n'a pas de colonne « id » (la couche
            # PostgreSQL ajouterait sinon « RETURNING id »).
            db.execute("INSERT INTO user_notification_settings (user_id, watch_email, "
                       "updated_at) VALUES (?, ?, ?) RETURNING user_id",
                       (user_id, 1 if enabled else 0, utcnow())).fetchone()
    return enabled


def _digest_body(lines: list[str], extra: int) -> str:
    more = f"\n… et {extra} autre(s) alerte(s).\n" if extra else ""
    return ("Bonjour,\n\nDes textes que vous suivez ont changé dans le corpus Xeer AI :\n\n"
            + "\n".join(lines) + f"\n{more}\nDétail et comparaison des versions :\n"
            f"{config.PUBLIC_BASE_URL}/watch.html\n\n"
            "Ces alertes reposent sur les publications du corpus et les liens posés par un "
            "éditeur ; elles ne remplacent pas la lecture du Journal officiel.\n"
            "Pour ne plus les recevoir par email : page Veille réglementaire, case "
            "« Recevoir les alertes par email ».\n\n"
            f"— Xeer AI (message automatique)\n{DISCLAIMER}\n")


def queue_watch_alert(db, *, user_id: int, line: str) -> None:
    """Ajoute une alerte au récapitulatif en attente du compte (dans la transaction
    de la veille, sous son propre point de sauvegarde : jamais bloquant)."""
    if not _ready():
        return
    db.execute("SAVEPOINT watch_email")
    try:
        pref = db.execute("SELECT s.watch_email, u.email FROM user_notification_settings s "
                          "JOIN users u ON u.id = s.user_id WHERE s.user_id = ?",
                          (user_id,)).fetchone()
        if not pref or not pref["watch_email"] or not mailer.valid_address(pref["email"]):
            db.execute("RELEASE SAVEPOINT watch_email")
            return
        row = db.execute("SELECT id, digest_lines FROM email_outbox "
                         "WHERE template = 'watch_digest' "
                         "AND user_id = ? AND status = 'pending' AND attempts = 0 "
                         "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        line = line.replace("\n", " ")[:300]
        if row is None:
            row_id = _insert(db, template="watch_digest", to_email=pref["email"],
                             subject="Veille réglementaire : 1 alerte",
                             body=_digest_body([line], 0), user_id=user_id)
            db.execute("UPDATE email_outbox SET digest_lines = ? WHERE id = ?", (line, row_id))
        else:
            lines = (row["digest_lines"] or "").split("\n")
            lines.append(line)
            shown, extra = lines[:MAX_DIGEST_LINES], max(0, len(lines) - MAX_DIGEST_LINES)
            db.execute("UPDATE email_outbox SET subject = ?, body_text = ?, digest_lines = ? "
                       "WHERE id = ?",
                       (f"Veille réglementaire : {len(lines)} alertes",
                        _digest_body(shown, extra), "\n".join(lines[:MAX_DIGEST_LINES * 20]),
                        row["id"]))
        db.execute("RELEASE SAVEPOINT watch_email")
    except Exception:  # noqa: BLE001
        db.execute("ROLLBACK TO SAVEPOINT watch_email")
        db.execute("RELEASE SAVEPOINT watch_email")
        log.warning("Alerte de veille non mise en file d'envoi", exc_info=True)


# --------------------------------------------------------------------------
# Envoi de la file
# --------------------------------------------------------------------------
def _due(row: dict, now: datetime) -> bool:
    if not row["attempts"] or not row["last_attempt_at"]:
        return True
    last = datetime.fromisoformat(row["last_attempt_at"])
    return now - last >= timedelta(minutes=2 ** min(row["attempts"], 8))


def drain(limit: int = 50, *, dry_run: bool = False) -> dict:
    """Envoie les emails en attente. Sûr à lancer en parallèle (réservation par ligne)."""
    report = {"sent": 0, "failed": 0, "retry": 0, "skipped": 0, "dry_run": dry_run}
    ready, reason = mailer.configured()
    if not ready:
        report["reason"] = reason
        return report
    now = datetime.now(timezone.utc)
    with get_db() as db:
        rows = [dict(r) for r in db.execute(
            "SELECT id, to_email, subject, body_text, body_stored, attempts, last_attempt_at "
            "FROM email_outbox WHERE status = 'pending' ORDER BY id LIMIT ?",
            (limit * 4,)).fetchall()]
    for row in [r for r in rows if _due(r, now)][:limit]:
        if not row["body_stored"]:
            _mark(row["id"], ok=False, error="Contenu non conservé : renvoi impossible.",
                  final=True)
            report["failed"] += 1
            continue
        if dry_run:
            report["skipped"] += 1
            continue
        with get_db() as db:
            claimed = db.execute(
                "UPDATE email_outbox SET status = 'sending', attempts = attempts + 1, "
                "last_attempt_at = ? WHERE id = ? AND status = 'pending'",
                (utcnow(), row["id"])).rowcount
        if not claimed:
            continue            # pris par un autre envoi
        try:
            mailer.send(mailer.build_message(row["to_email"], row["subject"], row["body_text"]))
        except mailer.MailError as exc:
            final = row["attempts"] + 1 >= config.EMAIL_MAX_ATTEMPTS
            _mark(row["id"], ok=False, error=str(exc), final=final)
            report["failed" if final else "retry"] += 1
            continue
        _mark(row["id"], ok=True)
        report["sent"] += 1
    return report


def drain_quietly() -> None:
    """Tâche de fond après une requête : jamais d'exception."""
    try:
        drain(limit=20)
    except Exception:  # noqa: BLE001
        log.warning("Envoi de la file d'emails interrompu", exc_info=True)


def send_test(to_email: str) -> None:
    """Email de test (super_admin, vers sa propre adresse) : envoi direct, journalisé."""
    subject = "Xeer AI : email de test"
    body = ("Ceci est un email de test envoyé depuis l'espace administrateur de Xeer AI.\n"
            "Si vous le recevez, la configuration SMTP fonctionne.\n")
    with get_db() as db:
        row_id = _insert(db, template="test", to_email=to_email, subject=subject, body=body,
                         status="sending")
        db.execute("UPDATE email_outbox SET attempts = 1, last_attempt_at = ? WHERE id = ?",
                   (utcnow(), row_id))
    try:
        mailer.send(mailer.build_message(to_email, subject, body))
    except mailer.MailError as exc:
        _mark(row_id, ok=False, error=str(exc), final=True)
        raise
    _mark(row_id, ok=True)


def status() -> dict:
    ready, reason = mailer.configured()
    with get_db() as db:
        counts = {r["status"]: r["n"] for r in db.execute(
            "SELECT status, COUNT(*) AS n FROM email_outbox GROUP BY status").fetchall()}
        recent = [dict(r) for r in db.execute(
            "SELECT id, created_at, template, to_email, subject, status, attempts, last_error, "
            "sent_at FROM email_outbox ORDER BY id DESC LIMIT 30").fetchall()]
    return {"configured": ready, "reason": reason,
            "settings": {"host": config.SMTP_HOST or None, "port": config.SMTP_PORT,
                         "security": config.SMTP_SECURITY, "from": config.EMAIL_FROM or None,
                         "public_base_url": config.PUBLIC_BASE_URL or None},
            "counts": counts, "recent": recent}
