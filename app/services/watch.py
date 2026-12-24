"""Veille réglementaire (phase 10) : articles suivis et alertes.

Backlog : « alerte quand un document publié modifie un article suivi ».

Un compte suit un article du corpus PUBLIC publié, identifié par (document,
numéro d'article) : le suivi survit aux nouvelles versions. Les alertes naissent
d'événements du corpus, jamais d'une déduction du LLM :
  - publication d'une nouvelle version du document : article modifié (texte
    différent, espaces ignorés) ou retiré, par comparaison avec la version
    publiée qu'elle remplace ;
  - acte modificatif PUBLIÉ lié à l'article par un éditeur (legal_amendments,
    décision explicite et justifiée de la bibliothèque) : alerte à
    l'enregistrement du lien si l'acte est déjà publié, sinon à sa publication ;
  - statut juridique documenté (set-status) posé sur l'article d'une version
    publiée.

Les alertes sont écrites dans la MÊME transaction que l'événement, sous un
point de sauvegarde : une erreur de la veille est journalisée et n'empêche
jamais une publication. Chaque lecture est filtrée par user_id côté serveur.
Aucun e-mail n'est envoyé (pas de service d'envoi dans le projet) : alertes
dans l'application.
"""
from __future__ import annotations

import difflib
import json
import logging
import re

from app import config, database
from app.database import get_db

log = logging.getLogger(__name__)

KINDS = ("modified", "removed", "amended", "repealed", "status_changed")
KIND_FR = {
    "modified": "Texte modifié par une nouvelle version publiée",
    "removed": "Article absent de la nouvelle version publiée",
    "amended": "Modifié par un acte publié",
    "repealed": "Abrogé par un acte publié",
    "status_changed": "Statut juridique mis à jour",
}
MAX_FOLLOWS = 200


class WatchError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _tables_exist(db) -> bool:
    if not database.IS_POSTGRES:
        return False
    row = db.execute("SELECT to_regclass('regulatory_alerts') IS NOT NULL AS ok").fetchone()
    return bool(dict(row)["ok"])


def available() -> tuple[bool, str | None]:
    if not config.REGULATORY_WATCH_ENABLED:
        return False, "Veille réglementaire désactivée (REGULATORY_WATCH_ENABLED=0)."
    if not database.IS_POSTGRES:
        return False, "Veille réglementaire : PostgreSQL requis."
    with get_db() as db:
        if not _tables_exist(db):
            return False, "Veille réglementaire : migration 0010 non appliquée."
    return True, None


def _require() -> None:
    ok, reason = available()
    if not ok:
        raise WatchError(reason, 503)


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _article_text(db, version_id: int, article_number: str) -> tuple[str | None, dict | None]:
    """Texte complet d'un article dans une version (parties réassemblées dans l'ordre)."""
    rows = [dict(r) for r in db.execute(
        "SELECT id, article_label, text, legal_status, page_number FROM legal_articles "
        "WHERE version_id = ? AND article_number = ? ORDER BY position, chunk_index",
        (version_id, article_number)).fetchall()]
    if not rows:
        return None, None
    return "\n".join(r["text"] for r in rows), rows[0]


# --------------------------------------------------------------------------
# Suivis
# --------------------------------------------------------------------------
_PUBLIC_ARTICLE = (
    "SELECT a.id, a.article_number, a.article_label, a.document_id AS document_pk, "
    "d.document_id, d.title FROM legal_articles a "
    "JOIN legal_documents d ON d.id = a.document_id "
    "WHERE a.id = ? AND a.validation_status = 'published' AND a.organization_id IS NULL "
    "AND d.organization_id IS NULL")


def follow(user_id: int, article_id: int) -> dict:
    _require()
    with get_db() as db:
        row = db.execute(_PUBLIC_ARTICLE, (article_id,)).fetchone()
        if row is None:
            raise WatchError("Article introuvable ou non publié.", 404)
        art = dict(row)
        if not (art["article_number"] or "").strip():
            raise WatchError("Ce passage n'a pas de numéro d'article : il ne peut pas être suivi "
                             "d'une version à l'autre.")
        count = dict(db.execute("SELECT count(*) AS n FROM legal_article_follows "
                                "WHERE user_id = ?", (user_id,)).fetchone())["n"]
        existing = db.execute(
            "SELECT id FROM legal_article_follows WHERE user_id = ? AND document_id = ? "
            "AND article_number = ?", (user_id, art["document_pk"], art["article_number"])
        ).fetchone()
        if existing is None:
            if count >= MAX_FOLLOWS:
                raise WatchError(f"Limite de {MAX_FOLLOWS} articles suivis atteinte.")
            db.execute("INSERT INTO legal_article_follows (user_id, document_id, article_number) "
                       "VALUES (?, ?, ?)", (user_id, art["document_pk"], art["article_number"]))
    return {"document_id": art["document_id"], "title": art["title"],
            "article_number": art["article_number"], "article_label": art["article_label"],
            "following": True}


def unfollow(user_id: int, follow_id: int) -> bool:
    _require()
    with get_db() as db:
        cur = db.execute("DELETE FROM legal_article_follows WHERE id = ? AND user_id = ?",
                         (follow_id, user_id))
        return (cur.rowcount or 0) > 0


def is_following(user_id: int, article_id: int) -> int | None:
    """Identifiant du suivi de l'article (toutes versions), ou None."""
    _require()
    with get_db() as db:
        row = db.execute(
            "SELECT f.id FROM legal_article_follows f JOIN legal_articles a "
            "ON a.document_id = f.document_id AND a.article_number = f.article_number "
            "WHERE f.user_id = ? AND a.id = ?", (user_id, article_id)).fetchone()
    return dict(row)["id"] if row else None


def list_follows(user_id: int) -> list[dict]:
    """Articles suivis, avec leur état ACTUEL dans la version publiée (s'il y en a une)."""
    _require()
    with get_db() as db:
        rows = db.execute(
            "SELECT f.id, f.article_number, f.created_at, d.document_id, d.title, "
            "(SELECT a.id FROM legal_articles a WHERE a.document_id = f.document_id "
            " AND a.article_number = f.article_number AND a.validation_status = 'published' "
            " ORDER BY a.position, a.chunk_index LIMIT 1) AS article_id, "
            "(SELECT a.article_label FROM legal_articles a WHERE a.document_id = f.document_id "
            " AND a.article_number = f.article_number ORDER BY a.version_id DESC, a.position "
            " LIMIT 1) AS article_label, "
            "(SELECT a.legal_status FROM legal_articles a WHERE a.document_id = f.document_id "
            " AND a.article_number = f.article_number AND a.validation_status = 'published' "
            " ORDER BY a.position, a.chunk_index LIMIT 1) AS legal_status, "
            "(SELECT count(*) FROM regulatory_alerts r WHERE r.follow_id = f.id "
            " AND r.read_at IS NULL) AS unread "
            "FROM legal_article_follows f JOIN legal_documents d ON d.id = f.document_id "
            "WHERE f.user_id = ? ORDER BY d.title, f.article_number", (user_id,)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["created_at"] = str(r["created_at"])
        r["published"] = r["article_id"] is not None
        out.append(r)
    return out


# --------------------------------------------------------------------------
# Alertes
# --------------------------------------------------------------------------
def _alert_row(r) -> dict:
    r = dict(r)
    for k in ("created_at", "read_at"):
        r[k] = str(r[k]) if r[k] is not None else None
    if isinstance(r.get("details"), str):
        r["details"] = json.loads(r["details"])
    r["kind_label"] = KIND_FR.get(r["kind"], r["kind"])
    return r


_ALERT_SQL = (
    "SELECT r.id, r.kind, r.article_number, r.version_id, r.previous_version_id, "
    "r.details, r.created_at, r.read_at, d.document_id, d.title "
    "FROM regulatory_alerts r JOIN legal_documents d ON d.id = r.document_id ")


def list_alerts(user_id: int, *, unread_only: bool = False, limit: int = 100) -> list[dict]:
    _require()
    sql = _ALERT_SQL + "WHERE r.user_id = ?"
    if unread_only:
        sql += " AND r.read_at IS NULL"
    with get_db() as db:
        rows = db.execute(sql + " ORDER BY r.id DESC LIMIT ?", (user_id, limit)).fetchall()
    return [_alert_row(r) for r in rows]


def unread_count(user_id: int) -> int:
    with get_db() as db:
        if not _tables_exist(db):
            return 0
        return dict(db.execute("SELECT count(*) AS n FROM regulatory_alerts WHERE user_id = ? "
                               "AND read_at IS NULL", (user_id,)).fetchone())["n"]


def _diff(old: str, new: str) -> list[list[str]]:
    """Différence mot à mot : [["equal"|"delete"|"insert", texte], …] (rendu échappé côté client)."""
    a, b = re.findall(r"\S+\s*", old or ""), re.findall(r"\S+\s*", new or "")
    out: list[list[str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op in ("equal", "delete", "replace") and i2 > i1:
            out.append(["equal" if op == "equal" else "delete", "".join(a[i1:i2])])
        if op in ("insert", "replace") and j2 > j1:
            out.append(["insert", "".join(b[j1:j2])])
    return out


def get_alert(user_id: int, alert_id: int) -> dict:
    """Une alerte, marquée lue, avec l'ancienne et la nouvelle rédaction (corpus public)."""
    _require()
    with get_db() as db:
        row = db.execute(_ALERT_SQL + "WHERE r.id = ? AND r.user_id = ?",
                         (alert_id, user_id)).fetchone()
        if row is None:
            raise WatchError("Alerte introuvable.", 404)
        alert = _alert_row(row)
        if alert["read_at"] is None:
            db.execute("UPDATE regulatory_alerts SET read_at = now() WHERE id = ?", (alert_id,))
        old = new = None
        if alert["previous_version_id"]:
            old, _ = _article_text(db, alert["previous_version_id"], alert["article_number"])
        if alert["version_id"]:
            new, meta = _article_text(db, alert["version_id"], alert["article_number"])
            if meta:
                alert["article_id"] = meta["id"]
    alert["old_text"], alert["new_text"] = old, new
    alert["diff"] = _diff(old, new) if (old is not None and new is not None) else None
    return alert


def mark_all_read(user_id: int) -> int:
    _require()
    with get_db() as db:
        cur = db.execute("UPDATE regulatory_alerts SET read_at = now() WHERE user_id = ? "
                         "AND read_at IS NULL", (user_id,))
        return cur.rowcount or 0


# --------------------------------------------------------------------------
# Événements du corpus (appelés DANS la transaction de law_store)
# --------------------------------------------------------------------------
def _guarded(name: str, db, fn, *args) -> int:
    """Exécute `fn` sous un point de sauvegarde : la veille ne bloque jamais le corpus."""
    if not _tables_exist(db):
        return 0
    db.execute("SAVEPOINT regulatory_watch")
    try:
        n = fn(db, *args)
    except Exception:  # noqa: BLE001 — journalisé, la publication continue
        db.execute("ROLLBACK TO SAVEPOINT regulatory_watch")
        log.exception("Veille réglementaire : échec de %s (publication non bloquée).", name)
        return 0
    db.execute("RELEASE SAVEPOINT regulatory_watch")
    return n


def _insert(db, follow: dict, *, kind: str, version_id, previous_version_id=None,
            amendment_id=None, event_key: str, details: dict) -> int:
    cur = db.execute(
        "INSERT INTO regulatory_alerts (follow_id, user_id, kind, document_id, article_number, "
        "version_id, previous_version_id, amendment_id, event_key, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb) ON CONFLICT (follow_id, event_key) DO NOTHING",
        (follow["id"], follow["user_id"], kind, follow["document_id"], follow["article_number"],
         version_id, previous_version_id, amendment_id, event_key,
         json.dumps(details, ensure_ascii=False, default=str)))
    return cur.rowcount or 0


def _follows(db, document_pk: int, numbers: list[str] | None = None) -> list[dict]:
    sql = ("SELECT id, user_id, document_id, article_number FROM legal_article_follows "
           "WHERE document_id = ?")
    params: tuple = (document_pk,)
    if numbers is not None:
        sql += " AND article_number = ANY(?)"
        params += (list(numbers),)
    return [dict(r) for r in db.execute(sql, params).fetchall()]


def _version_label(db, version_id: int | None) -> str | None:
    if not version_id:
        return None
    row = db.execute("SELECT version_label FROM legal_document_versions WHERE id = ?",
                     (version_id,)).fetchone()
    return dict(row)["version_label"] if row else None


def _publish(db, document_pk: int, version_id: int, previous: list[int]) -> int:
    n = 0
    # 1) Nouvelle version d'un document suivi : comparaison avec la version remplacée.
    follows = _follows(db, document_pk)
    if follows and previous:
        prev = max(previous)
        for f in follows:
            old, old_meta = _article_text(db, prev, f["article_number"])
            if old is None:
                continue        # article absent de l'ancienne version : rien à signaler
            new, new_meta = _article_text(db, version_id, f["article_number"])
            label = (new_meta or old_meta)["article_label"]
            base = {"article_label": label, "version_label": _version_label(db, version_id),
                    "previous_version_label": _version_label(db, prev)}
            if new is None:
                n += _insert(db, f, kind="removed", version_id=version_id,
                             previous_version_id=prev, event_key=f"publish:{version_id}",
                             details=base)
            elif _norm(new) != _norm(old):
                n += _insert(db, f, kind="modified", version_id=version_id,
                             previous_version_id=prev, event_key=f"publish:{version_id}",
                             details=base)
    # 2) Ce document est un acte modificatif déjà lié à des articles : il devient publié.
    rows = db.execute(
        "SELECT m.id FROM legal_amendments m WHERE m.amending_document_id = ?",
        (document_pk,)).fetchall()
    for r in rows:
        n += _amendment(db, dict(r)["id"])
    return n


def _amendment(db, amendment_id: int) -> int:
    row = db.execute(
        "SELECT m.id, m.effect, m.note, m.effective_date, m.amending_article_number, "
        "m.target_version_id, m.amending_document_id, a.article_number, a.article_label, "
        "a.document_id AS target_document_pk, tv.validation_status AS target_status, "
        "src.title AS amending_title, src.document_id AS amending_slug, "
        "EXISTS (SELECT 1 FROM legal_document_versions sv WHERE sv.document_id = src.id "
        "        AND sv.validation_status = 'published') AS amending_published "
        "FROM legal_amendments m JOIN legal_articles a ON a.id = m.target_article_id "
        "JOIN legal_document_versions tv ON tv.id = m.target_version_id "
        "JOIN legal_documents src ON src.id = m.amending_document_id WHERE m.id = ?",
        (amendment_id,)).fetchone()
    if row is None:
        return 0
    m = dict(row)
    # « Un document PUBLIÉ modifie un article suivi » : l'acte doit être publié,
    # et l'article visé appartenir à la version publiée (celle que l'on suit).
    if not m["amending_published"] or m["target_status"] != "published" or not m["article_number"]:
        return 0
    n = 0
    key = f"amend:{m['amending_document_id']}:{m['target_version_id']}:{m['effect']}"
    for f in _follows(db, m["target_document_pk"], [m["article_number"]]):
        n += _insert(db, f, kind=m["effect"], version_id=m["target_version_id"],
                     amendment_id=m["id"], event_key=key, details={
                         "article_label": m["article_label"], "note": m["note"],
                         "amending_title": m["amending_title"],
                         "amending_document_id": m["amending_slug"],
                         "amending_article": m["amending_article_number"],
                         "effective_date": m["effective_date"]})
    return n


def _status(db, version_id: int, legal_status: str, reason: str,
            article_numbers: list[str] | None, stamp: str) -> int:
    v = db.execute("SELECT document_id, validation_status FROM legal_document_versions "
                   "WHERE id = ?", (version_id,)).fetchone()
    if v is None or dict(v)["validation_status"] != "published":
        return 0
    n = 0
    for f in _follows(db, dict(v)["document_id"], article_numbers):
        _, meta = _article_text(db, version_id, f["article_number"])
        if meta is None:
            continue
        n += _insert(db, f, kind="status_changed", version_id=version_id,
                     event_key=f"status:{version_id}:{legal_status}:{stamp}",
                     details={"article_label": meta["article_label"],
                              "legal_status": legal_status, "reason": reason})
    return n


def on_publish(db, document_pk: int, version_id: int, previous_versions: list[int]) -> int:
    return _guarded("publish", db, _publish, document_pk, version_id, previous_versions)


def on_amendment(db, amendment_ids: list[int]) -> int:
    return _guarded("amendment", db,
                    lambda d, ids: sum(_amendment(d, i) for i in ids), amendment_ids)


def on_status(db, version_id: int, legal_status: str, reason: str,
              article_numbers: list[str] | None, stamp: str) -> int:
    return _guarded("status", db, _status, version_id, legal_status, reason,
                    article_numbers, stamp)
