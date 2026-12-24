"""Vue publique de la plateforme pour la page d'accueil (phase 11).

GET /api/public/overview : ce qui est RÉELLEMENT disponible sur ce serveur et les
volumes RÉELS des corpus, lus à la source (dossier des pages du Xeer, index
chargé, tables du corpus djibouti_law). Aucun chiffre saisi à la main : une
valeur inconnue vaut null et la page d'accueil ne l'affiche pas.

Publique, sans authentification : aucune donnée personnelle ni d'organisation.
Mise en cache 5 minutes pour ne pas solliciter la base à chaque visite.
"""
from __future__ import annotations

import logging
import os
import threading
import time

from fastapi import APIRouter, Response

from app import config, database

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/public", tags=["public"])

CACHE_SECONDS = 300
_cache: dict = {"at": 0.0, "data": None}
_lock = threading.Lock()


def _xeer() -> dict:
    pages = None
    try:
        if config.XEER_PAGES_DIR.is_dir():
            pages = sum(1 for _ in config.XEER_PAGES_DIR.glob("page_*.txt")) or None
    except OSError:
        pages = None
    passages = None
    try:
        from app.services import rag

        # Lecture seule du nombre de passages de la collection xeer_chunks : index
        # déjà chargé par le moteur, sinon client Chroma sur le même dossier (mêmes
        # réglages, partagé par Chroma ; sans modèle d'embedding). Logique du
        # moteur Xeer inchangée.
        collection = getattr(rag, "_collection", None)
        if collection is None and os.path.isdir(config.DB_DIR):
            import chromadb

            collection = chromadb.PersistentClient(path=config.DB_DIR).get_collection(
                config.COLLECTION_NAME)
        if collection is not None:
            passages = collection.count() or None
    except Exception:  # noqa: BLE001 — valeur inconnue : non affichée
        passages = None
    return {"available": True, "pages": pages, "passages": passages,
            "languages": ["so", "ar", "fr", "en"]}


def _law(available: bool) -> dict:
    out = {"available": available, "documents": None, "articles": None,
           "last_published": None, "languages": ["fr", "en", "ar"]}
    if not (available and database.IS_POSTGRES):
        return out
    try:
        with database.get_db() as db:
            row = dict(db.execute(
                "SELECT count(DISTINCT v.document_id) AS documents, "
                "max(v.validation_date) AS last_published FROM legal_document_versions v "
                "JOIN legal_documents d ON d.id = v.document_id "
                "WHERE v.validation_status = 'published' AND d.organization_id IS NULL"
            ).fetchone())
            articles = dict(db.execute(
                "SELECT count(DISTINCT (document_id, article_number)) AS n FROM legal_articles "
                "WHERE validation_status = 'published' AND organization_id IS NULL "
                "AND article_number IS NOT NULL").fetchone())["n"]
        out["documents"] = row["documents"]
        out["articles"] = articles
        out["last_published"] = (row["last_published"].date().isoformat()
                                 if row["last_published"] else None)
    except Exception:  # noqa: BLE001 — la page d'accueil ne doit jamais casser
        log.exception("Vue publique : lecture du corpus djibouti_law impossible.")
    return out


def overview() -> dict:
    from app.engines.orchestrator import orchestrator
    from app.orgs import documents as org_documents
    from app.services import watch

    engines = {e["id"]: e["available"] for e in orchestrator.describe()}
    law_ok = bool(engines.get("law"))
    docs_ok, _ = org_documents.available()
    try:
        watch_ok, _ = watch.available()
    except Exception:  # noqa: BLE001
        watch_ok = False
    return {
        "xeer": _xeer(),
        "law": _law(law_ok),
        "comparison": {"available": bool(engines.get("comparison"))},
        "features": {
            "organizations": True,
            "org_documents": docs_ok,
            # Analyse de contrats : porte sur les documents privés de l'organisation.
            "contract_analysis": docs_ok,
            # Rédaction, espaces et veille reposent sur le moteur Droit.
            "document_generation": law_ok,
            "workspaces": law_ok,
            "regulatory_watch": law_ok and watch_ok,
        },
        "plans": {
            "free_quota": config.PLANS["free"]["quota"],
            "premium_price_usd": config.PREMIUM_PRICE_USD,
        },
    }


@router.get("/overview")
def public_overview(response: Response):
    now = time.monotonic()
    with _lock:
        if _cache["data"] is None or now - _cache["at"] > CACHE_SECONDS:
            _cache["data"], _cache["at"] = overview(), now
        data = _cache["data"]
    response.headers["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    return data
