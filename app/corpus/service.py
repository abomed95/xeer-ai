"""Élargissement du corpus (phase 12) : couverture, plan de corpus, évaluations enregistrées.

Toutes les valeurs sont lues dans la base (jamais saisies à la main) : nombre de textes
publiés par domaine, statuts « à vérifier », évaluations réellement exécutées.
PostgreSQL uniquement, corpus PUBLIC (organization_id IS NULL).
"""
from __future__ import annotations

import hashlib
import json

from app import workspaces
from app.corpus import campaigns
from app.corpus.campaigns import CampaignError
from app.database import get_db
from app.rag.hybrid_search import _ACCENTED, _PLAIN
from app.rag.law_store import _jsonable, require_postgres

_FOLD_DOMAIN = f"lower(btrim(translate(d.domain, '{_ACCENTED}', '{_PLAIN}')))"
MAX_DETAILS = 200


def _folded(c: campaigns.Campaign) -> list[str]:
    return [workspaces.fold(d) for d in c.domains]


def _row(r) -> dict:
    return {k: _jsonable(v) for k, v in dict(r).items()}


# --------------------------------------------------------------------------
# Couverture
# --------------------------------------------------------------------------
def coverage(code: str, db=None) -> dict:
    c = campaigns.get(code)
    if db is None:
        require_postgres()
        with get_db() as conn:
            return coverage(code, conn)
    domains = _folded(c)
    docs = [dict(r) for r in db.execute(
        "SELECT d.id AS document_pk, d.document_id, d.title, d.domain, d.legal_status, "
        "max(v.id) FILTER (WHERE v.validation_status = 'published') AS published_version, "
        "max(v.validation_date) FILTER (WHERE v.validation_status = 'published') AS published_at, "
        "bool_or(v.validation_status IN ('draft', 'pending_review', 'validated')) AS in_progress "
        f"FROM legal_documents d JOIN legal_document_versions v ON v.document_id = d.id "
        f"WHERE d.organization_id IS NULL AND {_FOLD_DOMAIN} = ANY(?) "
        "GROUP BY d.id ORDER BY d.title", (domains,)).fetchall()]
    published = [d for d in docs if d["published_version"]]
    articles = db.execute(
        "SELECT count(DISTINCT (a.document_id, a.article_number)) AS n FROM legal_articles a "
        "JOIN legal_documents d ON d.id = a.document_id WHERE a.validation_status = 'published' "
        "AND a.organization_id IS NULL AND a.article_number IS NOT NULL "
        f"AND {_FOLD_DOMAIN} = ANY(?)",
        (domains,)).fetchone()["n"]
    # Empreinte du corpus du domaine : change à chaque publication ou retrait.
    fingerprint = hashlib.sha256(json.dumps(
        sorted(d["published_version"] for d in published)).encode()).hexdigest()[:16]
    dates = [d["published_at"] for d in published if d["published_at"]]
    return {
        "published_documents": len(published),
        "published_articles": articles,
        "in_progress_documents": sum(bool(d["in_progress"]) for d in docs),
        "to_verify_documents": sum(d["legal_status"] == "to_verify" for d in published),
        "last_published": _jsonable(max(dates)) if dates else None,
        "corpus_fingerprint": fingerprint if published else None,
        "documents": [
            {"document_pk": d["document_pk"], "document_id": d["document_id"], "title": d["title"],
             "domain": d["domain"], "legal_status": d["legal_status"],
             "published": bool(d["published_version"]), "in_progress": bool(d["in_progress"])}
            for d in docs],
    }


def unclassified(db) -> dict:
    """Textes publiés sans domaine ou hors campagne : ils ne comptent dans aucune campagne."""
    rows = [dict(r) for r in db.execute(
        "SELECT DISTINCT d.id, d.domain FROM legal_documents d JOIN legal_document_versions v "
        "ON v.document_id = d.id WHERE d.organization_id IS NULL "
        "AND v.validation_status = 'published'").fetchall()]
    without = sum(not (r["domain"] or "").strip() for r in rows)
    outside = sum(bool((r["domain"] or "").strip()) and campaigns.for_domain(r["domain"]) is None
                  for r in rows)
    return {"published_without_domain": without, "published_outside_campaigns": outside}


def covered_domains(db=None) -> set[str]:
    """Domaines ayant au moins un texte publié (pour écarter les refus devenus caducs)."""
    if db is None:
        require_postgres()
        with get_db() as conn:
            return covered_domains(conn)
    return {dict(r)["domain"] for r in db.execute(
        "SELECT DISTINCT d.domain FROM legal_documents d JOIN legal_document_versions v "
        "ON v.document_id = d.id WHERE d.organization_id IS NULL AND d.domain IS NOT NULL "
        "AND v.validation_status = 'published'").fetchall()}


# --------------------------------------------------------------------------
# Plan de corpus (saisi par les éditeurs)
# --------------------------------------------------------------------------
_TARGET_SELECT = (
    "SELECT t.*, d.document_id AS document_slug, d.title AS document_title, "
    "EXISTS (SELECT 1 FROM legal_document_versions v WHERE v.document_id = t.document_id "
    "        AND v.validation_status = 'published') AS published "
    "FROM legal_corpus_targets t LEFT JOIN legal_documents d ON d.id = t.document_id ")


def list_targets(code: str, db) -> list[dict]:
    campaigns.get(code)
    return [_row(r) for r in db.execute(
        _TARGET_SELECT + "WHERE t.campaign = ? ORDER BY t.created_at, t.id", (code,)).fetchall()]


def _clean(value: str | None, limit: int) -> str | None:
    value = (value or "").strip()
    if len(value) > limit:
        raise CampaignError(f"Texte trop long (au plus {limit} caractères).")
    return value or None


def _check_document(db, document_pk: int | None) -> None:
    if document_pk is None:
        return
    row = db.execute("SELECT 1 FROM legal_documents WHERE id = ? AND organization_id IS NULL",
                     (document_pk,)).fetchone()
    if row is None:
        raise CampaignError("Document introuvable dans le corpus public.")


def create_target(code: str, *, title: str, actor: str, official_reference: str | None = None,
                  issuing_authority: str | None = None, notes: str | None = None,
                  status: str = "wanted", document_pk: int | None = None) -> dict:
    require_postgres()
    campaigns.get(code)
    title = _clean(title, 300)
    if not title:
        raise CampaignError("Le titre du texte est obligatoire.")
    if status not in campaigns.TARGET_STATUSES:
        raise CampaignError(f"Statut inconnu : {status}")
    with get_db() as db:
        _check_document(db, document_pk)
        new_id = db.execute(
            "INSERT INTO legal_corpus_targets (campaign, title, official_reference, "
            "issuing_authority, notes, status, document_id, created_by, updated_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (code, title, _clean(official_reference, 300), _clean(issuing_authority, 200),
             _clean(notes, 2000), status, document_pk, actor, actor)).fetchone()["id"]
        return _row(db.execute(_TARGET_SELECT + "WHERE t.id = ?", (new_id,)).fetchone())


UPDATABLE = {"title": 300, "official_reference": 300, "issuing_authority": 200, "notes": 2000}


def update_target(target_id: int, changes: dict, *, actor: str) -> dict:
    require_postgres()
    sets, params = [], []
    for key, value in changes.items():
        if key in UPDATABLE:
            value = _clean(value, UPDATABLE[key])
            if key == "title" and not value:
                raise CampaignError("Le titre du texte est obligatoire.")
        elif key == "status":
            if value not in campaigns.TARGET_STATUSES:
                raise CampaignError(f"Statut inconnu : {value}")
        elif key != "document_pk":
            continue
        sets.append(f"{'document_id' if key == 'document_pk' else key} = ?")
        params.append(value)
    with get_db() as db:
        if "document_pk" in changes:
            _check_document(db, changes["document_pk"])
        if sets:
            cur = db.execute(
                f"UPDATE legal_corpus_targets SET {', '.join(sets)}, updated_by = ?, "
                "updated_at = now() WHERE id = ? RETURNING id", (*params, actor, target_id))
            if cur.fetchone() is None:
                raise LookupError("Cible introuvable.")
        row = db.execute(_TARGET_SELECT + "WHERE t.id = ?", (target_id,)).fetchone()
        if row is None:
            raise LookupError("Cible introuvable.")
        return _row(row)


def delete_target(target_id: int) -> dict:
    require_postgres()
    with get_db() as db:
        row = db.execute("DELETE FROM legal_corpus_targets WHERE id = ? "
                         "RETURNING id, campaign, title", (target_id,)).fetchone()
    if row is None:
        raise LookupError("Cible introuvable.")
    return dict(row)


# --------------------------------------------------------------------------
# Évaluations enregistrées
# --------------------------------------------------------------------------
def record_run(code: str, report: dict, *, k: int, only_validated: bool, generated: bool,
               eval_sha256: str, actor: str) -> dict:
    require_postgres()
    campaigns.get(code)
    metrics = {key: v for key, v in report.items() if key != "details"}
    with get_db() as db:
        cov = coverage(code, db)
        corpus = {"fingerprint": cov["corpus_fingerprint"],
                  "published_documents": cov["published_documents"],
                  "published_articles": cov["published_articles"]}
        row = db.execute(
            "INSERT INTO legal_domain_eval_runs (campaign, created_by, k, only_validated, "
            "generated, eval_sha256, questions, metrics, corpus, details) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?::jsonb) RETURNING id, created_at",
            (code, actor, k, only_validated, generated, eval_sha256, report["questions"],
             json.dumps(metrics, ensure_ascii=False), json.dumps(corpus),
             json.dumps(report.get("details", [])[:MAX_DETAILS], ensure_ascii=False))).fetchone()
    return {"id": row["id"], "created_at": _jsonable(row["created_at"]), "corpus": corpus}


def _run(r) -> dict:
    out = _row(r)
    for key in ("metrics", "corpus", "details"):
        if isinstance(out.get(key), str):
            out[key] = json.loads(out[key])
    return out


def last_run(code: str, db) -> dict | None:
    row = db.execute("SELECT id, campaign, created_at, created_by, k, only_validated, generated, "
                     "eval_sha256, questions, metrics, corpus FROM legal_domain_eval_runs "
                     "WHERE campaign = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                     (code,)).fetchone()
    return _run(row) if row else None


def list_runs(code: str, limit: int = 20) -> list[dict]:
    require_postgres()
    campaigns.get(code)
    with get_db() as db:
        return [_run(r) for r in db.execute(
            "SELECT * FROM legal_domain_eval_runs WHERE campaign = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ?", (code, limit)).fetchall()]


# --------------------------------------------------------------------------
# Vue d'ensemble
# --------------------------------------------------------------------------
def summary(code: str, db) -> dict:
    c = campaigns.get(code)
    items, sha = campaigns.load_eval(code)
    stats = campaigns.eval_stats(items)
    cov = coverage(code, db)
    run = last_run(code, db)
    targets = list_targets(code, db)
    return {
        "code": c.code, "label": c.label, "domains": list(c.domains), "scope": c.scope,
        "order": c.order, "coverage": cov,
        "evaluation": {**stats, "eval_sha256": sha,
                       "file": f"app/corpus/evals/{c.code}.jsonl"},
        "last_run": run,
        "targets": targets,
        "targets_summary": {
            s: sum(t["status"] == s for t in targets) for s in campaigns.TARGET_STATUSES
        } | {"published": sum(bool(t["published"]) for t in targets)},
        "readiness": campaigns.readiness(coverage=cov, stats=stats, eval_sha256=sha,
                                         last_run=run),
    }


def overview() -> dict:
    require_postgres()
    with get_db() as db:
        return {"campaigns": [summary(c.code, db) for c in campaigns.CAMPAIGNS],
                "unclassified": unclassified(db),
                "thresholds": campaigns.thresholds(),
                "target_statuses": list(campaigns.TARGET_STATUSES)}


def campaign(code: str) -> dict:
    require_postgres()
    with get_db() as db:
        return summary(code, db)
