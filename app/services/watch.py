"""Veille réglementaire (phase 10) : articles suivis et alertes.

Backlog : « alerte quand un document publié modifie un article suivi ».

Un compte suit un article du corpus PUBLIC publié, identifié par (document,
numéro d'article), ou le TEXTE ENTIER (scope « document ») : le suivi survit aux
nouvelles versions. Les alertes naissent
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

KINDS = ("modified", "removed", "amended", "repealed", "status_changed", "new_version")
SCOPES = ("article", "document")
KIND_FR = {
    "modified": "Texte modifié par une nouvelle version publiée",
    "removed": "Article absent de la nouvelle version publiée",
    "amended": "Modifié par un acte publié",
    "repealed": "Abrogé par un acte publié",
    "status_changed": "Statut juridique mis à jour",
    "new_version": "Nouvelle version publiée du texte suivi",
}
MAX_FOLLOWS = 200
MAX_DIFFS = 30          # articles détaillés dans une alerte « texte entier »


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


def follow(user_id: int, article_id: int, scope: str = "article") -> dict:
    """Suivre l'article publié `article_id`, ou (scope « document ») tout son texte."""
    _require()
    if scope not in SCOPES:
        raise WatchError("Portée attendue : article ou document.")
    with get_db() as db:
        row = db.execute(_PUBLIC_ARTICLE, (article_id,)).fetchone()
        if row is None:
            raise WatchError("Article introuvable ou non publié.", 404)
        art = dict(row)
        number = (art["article_number"] or "").strip() or None
        if scope == "article" and number is None:
            raise WatchError("Ce passage n'a pas de numéro d'article : il ne peut pas être suivi "
                             "d'une version à l'autre (suivre le texte entier).")
        if scope == "document":
            number = None
        count = dict(db.execute("SELECT count(*) AS n FROM legal_article_follows "
                                "WHERE user_id = ?", (user_id,)).fetchone())["n"]
        existing = db.execute(
            "SELECT id FROM legal_article_follows WHERE user_id = ? AND document_id = ? "
            "AND scope = ? AND article_number IS NOT DISTINCT FROM ?",
            (user_id, art["document_pk"], scope, number)).fetchone()
        if existing is None:
            if count >= MAX_FOLLOWS:
                raise WatchError(f"Limite de {MAX_FOLLOWS} suivis atteinte.")
            db.execute("INSERT INTO legal_article_follows (user_id, document_id, scope, "
                       "article_number) VALUES (?, ?, ?, ?)",
                       (user_id, art["document_pk"], scope, number))
    return {"document_id": art["document_id"], "title": art["title"], "scope": scope,
            "article_number": number,
            "article_label": art["article_label"] if scope == "article" else None,
            "following": True}


def unfollow(user_id: int, follow_id: int) -> bool:
    _require()
    with get_db() as db:
        cur = db.execute("DELETE FROM legal_article_follows WHERE id = ? AND user_id = ?",
                         (follow_id, user_id))
        return (cur.rowcount or 0) > 0


def is_following(user_id: int, article_id: int) -> dict:
    """Suivis qui couvrent l'article : {"follow_id": article, "document_follow_id": texte}."""
    _require()
    with get_db() as db:
        rows = db.execute(
            "SELECT f.id, f.scope FROM legal_article_follows f JOIN legal_articles a "
            "ON a.document_id = f.document_id WHERE f.user_id = ? AND a.id = ? "
            "AND (f.scope = 'document' OR f.article_number = a.article_number)",
            (user_id, article_id)).fetchall()
    out = {"follow_id": None, "document_follow_id": None}
    for r in rows:
        r = dict(r)
        out["follow_id" if r["scope"] == "article" else "document_follow_id"] = r["id"]
    return out


def list_follows(user_id: int) -> list[dict]:
    """Articles suivis, avec leur état ACTUEL dans la version publiée (s'il y en a une)."""
    _require()
    with get_db() as db:
        rows = db.execute(
            "SELECT f.id, f.scope, f.article_number, f.created_at, d.document_id, d.title, "
            "d.legal_status AS document_status, "
            "EXISTS (SELECT 1 FROM legal_document_versions v WHERE v.document_id = d.id "
            " AND v.validation_status = 'published') AS document_published, "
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
            "WHERE f.user_id = ? ORDER BY d.title, f.scope DESC, f.article_number",
            (user_id,)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["created_at"] = str(r["created_at"])
        if r["scope"] == "document":
            r["published"] = bool(r["document_published"])
            r["legal_status"] = r["document_status"]
            r["article_label"] = None
        else:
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
        if alert["kind"] == "new_version":
            alert["changes"] = []
            for c in (alert["details"].get("changes") or [])[:MAX_DIFFS]:
                o, _ = _article_text(db, alert["previous_version_id"], c["article_number"]) \
                    if alert["previous_version_id"] else (None, None)
                n, meta = _article_text(db, alert["version_id"], c["article_number"]) \
                    if alert["version_id"] else (None, None)
                alert["changes"].append({
                    **c, "old_text": o, "new_text": n, "article_id": meta["id"] if meta else None,
                    "diff": _diff(o, n) if (o is not None and n is not None) else None})
            alert["old_text"] = alert["new_text"] = alert["diff"] = None
            return alert
        if alert["previous_version_id"] and alert["article_number"]:
            old, _ = _article_text(db, alert["previous_version_id"], alert["article_number"])
        if alert["version_id"] and alert["article_number"]:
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
            amendment_id=None, event_key: str, details: dict, article_number=...) -> int:
    number = follow["article_number"] if article_number is ... else article_number
    cur = db.execute(
        "INSERT INTO regulatory_alerts (follow_id, user_id, kind, document_id, article_number, "
        "version_id, previous_version_id, amendment_id, event_key, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb) ON CONFLICT (follow_id, event_key) DO NOTHING",
        (follow["id"], follow["user_id"], kind, follow["document_id"], number,
         version_id, previous_version_id, amendment_id, event_key,
         json.dumps(details, ensure_ascii=False, default=str)))
    inserted = cur.rowcount or 0
    if inserted:
        _queue_email(db, follow, kind, number)
    return inserted


def _queue_email(db, follow: dict, kind: str, number) -> None:
    """Phase 18 : récapitulatif par email, seulement si le compte l'a demandé."""
    from app.notify import outbox

    title = db.execute("SELECT title FROM legal_documents WHERE id = ?",
                       (follow["document_id"],)).fetchone()
    where = f"article {number}" if number else "texte entier"
    outbox.queue_watch_alert(db, user_id=follow["user_id"],
                             line=f"- {title['title'] if title else 'Document'}, {where} : "
                                  f"{KIND_FR.get(kind, kind)}")


def _doc_follows(db, document_pk: int) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT id, user_id, document_id, article_number FROM legal_article_follows "
        "WHERE document_id = ? AND scope = 'document'", (document_pk,)).fetchall()]


def _numbered_texts(db, version_id: int) -> dict[str, tuple[str, str]]:
    """{numéro: (libellé, texte réassemblé)} des articles numérotés d'une version."""
    out: dict[str, list] = {}
    for r in db.execute(
            "SELECT article_number, article_label, text FROM legal_articles WHERE version_id = ? "
            "AND article_number IS NOT NULL ORDER BY position, chunk_index",
            (version_id,)).fetchall():
        r = dict(r)
        entry = out.setdefault(r["article_number"], [r["article_label"], []])
        entry[1].append(r["text"])
    return {k: (v[0], "\n".join(v[1])) for k, v in out.items()}


def _follows(db, document_pk: int, numbers: list[str] | None = None) -> list[dict]:
    sql = ("SELECT id, user_id, document_id, article_number FROM legal_article_follows "
           "WHERE document_id = ? AND scope = 'article'")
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
    # 1 bis) Texte entier suivi : UNE alerte récapitulant les articles modifiés,
    # ajoutés ou retirés (rien si aucun texte d'article n'a changé).
    doc_follows = _doc_follows(db, document_pk)
    if doc_follows and previous:
        prev = max(previous)
        old_map, new_map = _numbered_texts(db, prev), _numbered_texts(db, version_id)
        changes = []
        for num in sorted(set(old_map) | set(new_map), key=_num_key):
            if num not in new_map:
                changes.append({"article_number": num, "article_label": old_map[num][0],
                                "change": "removed"})
            elif num not in old_map:
                changes.append({"article_number": num, "article_label": new_map[num][0],
                                "change": "added"})
            elif _norm(old_map[num][1]) != _norm(new_map[num][1]):
                changes.append({"article_number": num, "article_label": new_map[num][0],
                                "change": "modified"})
        if changes:
            details = {"changes": changes, "version_label": _version_label(db, version_id),
                       "previous_version_label": _version_label(db, prev),
                       "counts": {k: sum(1 for c in changes if c["change"] == k)
                                  for k in ("modified", "added", "removed")}}
            for f in doc_follows:
                n += _insert(db, f, kind="new_version", version_id=version_id,
                             previous_version_id=prev, event_key=f"publish:{version_id}",
                             details=details, article_number=None)
    # 2) Ce document est un acte modificatif déjà lié à des articles : il devient publié.
    rows = db.execute(
        "SELECT m.id FROM legal_amendments m WHERE m.amending_document_id = ?",
        (document_pk,)).fetchall()
    for r in rows:
        n += _amendment(db, dict(r)["id"])
    return n


def _num_key(num: str):
    """Tri naturel des numéros d'article (2 < 10 < 10 bis)."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", num or "")]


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
    details = {"article_label": m["article_label"], "note": m["note"],
               "amending_title": m["amending_title"], "amending_document_id": m["amending_slug"],
               "amending_article": m["amending_article_number"],
               "effective_date": m["effective_date"]}
    for f in _follows(db, m["target_document_pk"], [m["article_number"]]):
        n += _insert(db, f, kind=m["effect"], version_id=m["target_version_id"],
                     amendment_id=m["id"], event_key=key, details=details)
    # Texte entier suivi : une alerte par article visé (clé distincte par article).
    for f in _doc_follows(db, m["target_document_pk"]):
        n += _insert(db, f, kind=m["effect"], version_id=m["target_version_id"],
                     amendment_id=m["id"], event_key=f"{key}:{m['article_number']}",
                     details=details, article_number=m["article_number"])
    return n


def _status(db, version_id: int, legal_status: str, reason: str,
            article_numbers: list[str] | None, stamp: str) -> int:
    v = db.execute("SELECT document_id, validation_status FROM legal_document_versions "
                   "WHERE id = ?", (version_id,)).fetchone()
    if v is None or dict(v)["validation_status"] != "published":
        return 0
    n = 0
    for f in _doc_follows(db, dict(v)["document_id"]):
        n += _insert(db, f, kind="status_changed", version_id=version_id,
                     event_key=f"status:{version_id}:{legal_status}:{stamp}",
                     details={"legal_status": legal_status, "reason": reason,
                              "articles": sorted(article_numbers, key=_num_key)
                              if article_numbers else "all"},
                     article_number=None)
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
