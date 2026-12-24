"""Ouverture des sources citées (phase 5) : page du corpus, article, image de page.

Tout utilisateur connecté (les sources sont celles que les réponses citent).
Rien n'est servi hors du corpus public publié ; voir app/services/sources.py.
"""
from fastapi import APIRouter, Depends, HTTPException, Response

from app.deps import get_current_user
from app.ratelimit import rate_limit_user
from app.services import sources

router = APIRouter(prefix="/api/sources", tags=["sources"])

_PNG_HEADERS = {"Cache-Control": "private, max-age=3600"}


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


# Les routes .png sont déclarées AVANT leurs homologues JSON : « 3.png » ne
# doit pas être lu comme un numéro de page invalide.
@router.get("/xeer/pages/{page}.png",
            dependencies=[Depends(rate_limit_user("page_render", 120, 60))])
def xeer_page_image(page: int, user: dict = Depends(get_current_user)):
    try:
        png = sources.xeer_page_png(page)
    except sources.SourceNotFound as exc:
        raise _not_found(exc) from exc
    return Response(content=png, media_type="image/png", headers=_PNG_HEADERS)


@router.get("/xeer/pages/{page}")
def xeer_page(page: int, user: dict = Depends(get_current_user)):
    try:
        return sources.xeer_page(page)
    except sources.SourceNotFound as exc:
        raise _not_found(exc) from exc


@router.get("/law/articles/{article_id}")
def law_article(article_id: int, user: dict = Depends(get_current_user)):
    try:
        return sources.law_article(article_id)
    except sources.SourceNotFound as exc:
        raise _not_found(exc) from exc


@router.get("/law/versions/{version_id}/pages/{page}.png",
            dependencies=[Depends(rate_limit_user("page_render", 120, 60))])
def law_page_image(version_id: int, page: int, user: dict = Depends(get_current_user)):
    if not sources.law_version_is_public(version_id):
        raise HTTPException(status_code=404, detail="Document introuvable ou non publié.")
    # Même lecture (et même petit cache) que l'écran de validation.
    from app.ingest import pdf
    from app.routers.library import _original

    v, data = _original(version_id)
    if v["file_format"] not in (None, "pdf"):
        raise HTTPException(status_code=404, detail="Aperçu de page réservé aux PDF.")
    try:
        png = pdf.render_page_png(data, page)
    except ValueError as exc:
        raise _not_found(exc) from exc
    return Response(content=png, media_type="image/png", headers=_PNG_HEADERS)
