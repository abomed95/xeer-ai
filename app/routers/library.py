"""Bibliothèque juridique (phase 4) : dépôt, suivi des imports, validation.

Réservé aux rôles super_admin (dont le rôle historique « admin ») et
legal_editor, vérifiés côté serveur à CHAQUE route. Désactivé tant que
LAW_LIBRARY_ENABLED=0 (503) ou hors PostgreSQL.

Dépôt : corps brut de la requête (pas de multipart, donc pas de dépendance
python-multipart), métadonnées en paramètres d'URL, nom de fichier dans
l'en-tête X-Filename (encodé URI). Limite : LAW_MAX_FILE_MB, et 32 Mio par
requête sur Cloud Run en HTTP/1 : au-delà, utiliser la CLI.
"""
import urllib.parse
from collections import OrderedDict
from threading import Lock
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import config, database, workspaces
from app.corpus import campaigns as corpus_campaigns
from app.corpus import service as corpus_service
from app.database import get_db
from app.deps import get_current_user
from app.ingest import formats, pdf, worker
from app.ingest.pipeline import IngestError
from app.rag import law_store, storage
from app.ratelimit import _client_ip, rate_limit_user
from app.services import audit

router = APIRouter(prefix="/api/library", tags=["library"])


def _tables_ready() -> bool:
    try:
        with get_db() as db:
            return bool(db.execute(
                "SELECT to_regclass('legal_ingestion_jobs') IS NOT NULL AS ok").fetchone()["ok"])
    except Exception:  # noqa: BLE001
        return False


def library_user(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] not in law_store.LIBRARY_ROLES:
        raise HTTPException(status_code=403,
                            detail="Accès réservé aux rôles super_admin et legal_editor.")
    if not config.LAW_LIBRARY_ENABLED:
        raise HTTPException(status_code=503,
                            detail="Bibliothèque juridique désactivée (LAW_LIBRARY_ENABLED=0).")
    if not database.IS_POSTGRES or not _tables_ready():
        raise HTTPException(status_code=503,
                            detail="Bibliothèque juridique indisponible : PostgreSQL avec "
                                   "pgvector et migration 0004 requis.")
    return user


def super_admin(user: dict = Depends(library_user)) -> dict:
    if user["role"] not in law_store.SUPER_ADMIN_ROLES:
        raise HTTPException(status_code=403, detail="Action réservée au super_admin.")
    return user


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


# --------------------------------------------------------------------------
# Lecture
# --------------------------------------------------------------------------
@router.get("/status")
def status(user: dict = Depends(library_user)):
    return {"enabled": True, "runner": config.LAW_INGEST_RUNNER, "role": user["role"],
            "can_manage_roles": user["role"] in law_store.SUPER_ADMIN_ROLES,
            "max_file_mb": config.LAW_MAX_FILE_MB, "formats": sorted(formats.FORMATS),
            "ocr_available": pdf.ocr_available(),
            "injection_detector": config.LAW_INJECTION_DETECTOR}


@router.get("/counters")
def counters(user: dict = Depends(library_user)):
    return law_store.counters()


@router.get("/documents")
def documents(status: str | None = Query(None), domain: str | None = Query(None),
              user: dict = Depends(library_user)):
    try:
        return {"documents": law_store.list_documents(status=status or None,
                                                      domain=domain or None),
                "domains": law_store.list_domains(),
                "vocabulary": list(workspaces.LEGAL_DOMAINS)}
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


@router.get("/jobs")
def jobs(limit: int = Query(50, ge=1, le=200), user: dict = Depends(library_user)):
    return {"jobs": worker.list_jobs(limit)}


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: int, user: dict = Depends(library_user)):
    try:
        out = worker.retry(job_id, user["email"])
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc
    out["runner"] = worker.kick()
    return out


@router.get("/versions/{version_id}")
def version(version_id: int, user: dict = Depends(library_user)):
    try:
        return law_store.version_detail(version_id)
    except law_store.LawStoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# Petit cache des originaux (navigation page à page sans relire 50 Mo en base).
_file_cache: OrderedDict[str, bytes] = OrderedDict()
_file_cache_lock = Lock()


def _original(version_id: int) -> tuple[dict, bytes]:
    try:
        v = law_store.version_detail(version_id)
    except law_store.LawStoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    key = v["source_file"]
    with _file_cache_lock:
        data = _file_cache.get(key)
        if data is not None:
            _file_cache.move_to_end(key)
    if data is None:
        try:
            data = storage.get_storage().get(key)
        except storage.StorageError as exc:
            raise HTTPException(status_code=404, detail="Original introuvable.") from exc
        with _file_cache_lock:
            _file_cache[key] = data
            while len(_file_cache) > 2:
                _file_cache.popitem(last=False)
    return v, data


@router.get("/versions/{version_id}/pages/{page}.png",
            dependencies=[Depends(rate_limit_user("page_render", 120, 60))])
def page_image(version_id: int, page: int, user: dict = Depends(library_user)):
    v, data = _original(version_id)
    if v["file_format"] not in (None, "pdf"):
        raise HTTPException(status_code=404, detail="Aperçu de page réservé aux PDF.")
    try:
        png = pdf.render_page_png(data, page)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(content=png, media_type="image/png")


@router.get("/versions/{version_id}/original")
def original(version_id: int, user: dict = Depends(library_user)):
    v, data = _original(version_id)
    ext = "." + (v["file_format"] or "pdf")
    name = urllib.parse.quote(v["original_filename"] or f"document{ext}")
    return Response(content=data, media_type=formats.FORMATS.get(ext, "application/octet-stream"),
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}",
                             "Cache-Control": "private, no-store",
                             "Content-Security-Policy": "sandbox; default-src 'none'"})


# --------------------------------------------------------------------------
# Dépôt
# --------------------------------------------------------------------------
@router.post("/upload", status_code=202,
             dependencies=[Depends(rate_limit_user("library_upload", 60, 3600))])
async def upload(
    request: Request,
    document_id: str = Query(..., min_length=2, max_length=100),
    title: str = Query(..., min_length=1, max_length=500),
    document_type: str = Query(...),
    domain: str | None = Query(None, max_length=100),
    category: str | None = Query(None, max_length=100),
    official_reference: str | None = Query(None, max_length=300),
    issuing_authority: str | None = Query(None, max_length=300),
    publication_date: str | None = Query(None),
    effective_from: str | None = Query(None),
    effective_to: str | None = Query(None),
    source_url: str | None = Query(None, max_length=1000),
    version_label: str | None = Query(None, max_length=100),
    language: str = Query("fr", pattern="^(fr|en|ar)$"),
    allow_ocr: bool = Query(True),
    user: dict = Depends(library_user),
):
    filename = urllib.parse.unquote(request.headers.get("x-filename", "")).strip()
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1][:255]
    if not filename:
        raise HTTPException(status_code=400, detail="En-tête X-Filename manquant.")
    max_bytes = config.LAW_MAX_FILE_MB * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(status_code=413, detail=f"Fichier > {config.LAW_MAX_FILE_MB} Mo.")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_bytes:
            raise HTTPException(status_code=413, detail=f"Fichier > {config.LAW_MAX_FILE_MB} Mo.")
        chunks.append(chunk)
    data = b"".join(chunks)

    def _none(v):
        return v.strip() or None if isinstance(v, str) else v

    try:
        meta = law_store.DocumentMeta(
            document_id=document_id.strip(), title=title.strip(), document_type=document_type,
            domain=_none(domain), category=_none(category),
            official_reference=_none(official_reference),
            issuing_authority=_none(issuing_authority), publication_date=_none(publication_date),
            effective_from=_none(effective_from), effective_to=_none(effective_to),
            language=language, source_url=_none(source_url))
        job = await run_in_threadpool(
            worker.enqueue, filename=filename, data=data, meta=meta, actor=user["email"],
            version_label=_none(version_label), allow_ocr=allow_ocr)
    except worker.DuplicateUpload as dup:
        raise HTTPException(status_code=409, detail={
            "message": "Doublon : ce fichier (même SHA-256) est déjà dans le corpus ou en cours "
                       "d'import.", "job_id": dup.job["id"], "existing": dup.existing}) from dup
    except (IngestError, law_store.LawStoreError, ValueError) as exc:
        raise _bad_request(exc) from exc
    job["runner"] = worker.kick()
    from app.services import audit

    audit.record("import", user=user, target_type="legal_ingestion_job", target_id=job.get("id"),
                 details={"filename": filename, "document_id": meta.document_id,
                          "corpus": "djibouti_law"})
    return job


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
class ArticlePatch(BaseModel):
    changes: dict = Field(..., description="champs à corriger")


class DocumentPatch(BaseModel):
    changes: dict
    version_id: int | None = None


class ReviewRequest(BaseModel):
    note: str = Field(..., min_length=3, max_length=2000)


class TransitionRequest(BaseModel):
    reason: str | None = Field(None, max_length=2000)


class AmendmentRequest(BaseModel):
    amending_document_id: str = Field(..., min_length=2, max_length=100)
    effect: str = Field(..., pattern="^(amended|repealed)$")
    note: str = Field(..., min_length=3, max_length=2000)
    amending_article_number: str | None = Field(None, max_length=50)
    effective_date: str | None = None


class RoleRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    role: str = Field(..., pattern="^(user|legal_editor)$")


@router.patch("/articles/{article_id}")
def correct(article_id: int, payload: ArticlePatch, user: dict = Depends(library_user)):
    try:
        return law_store.correct_article(article_id, dict(payload.changes), user["email"])
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


@router.post("/articles/{article_id}/review-flags")
def review(article_id: int, payload: ReviewRequest, user: dict = Depends(library_user)):
    try:
        return law_store.review_flags(article_id, user["email"], payload.note)
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


def _send_watch_emails() -> None:
    from app.notify import outbox

    outbox.drain_quietly()


@router.post("/articles/{article_id}/amendments")
def amend(article_id: int, payload: AmendmentRequest, background: BackgroundTasks,
          user: dict = Depends(library_user)):
    # Phase 18 : les alertes de veille créées ici partent par email après la réponse.
    background.add_task(_send_watch_emails)
    try:
        return law_store.record_amendment(
            target_article_id=article_id, amending_document_id=payload.amending_document_id,
            effect=payload.effect, note=payload.note, actor=user["email"],
            amending_article_number=payload.amending_article_number,
            effective_date=payload.effective_date)
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


@router.patch("/documents/{document_pk}")
def edit_document(document_pk: int, payload: DocumentPatch, background: BackgroundTasks,
                  user: dict = Depends(library_user)):
    background.add_task(_send_watch_emails)
    try:
        return law_store.update_document_meta(document_pk, dict(payload.changes), user["email"],
                                              version_id=payload.version_id)
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


@router.post("/versions/{version_id}/{action}")
def transition(version_id: int, action: str, payload: TransitionRequest,
               background: BackgroundTasks, user: dict = Depends(library_user)):
    if action == "publish":
        background.add_task(_send_watch_emails)
    if action not in ("validate", "reject", "publish", "archive"):
        raise HTTPException(status_code=404, detail="Action inconnue.")
    if action == "reject" and not (payload.reason or "").strip():
        raise HTTPException(status_code=400, detail="Motif de rejet obligatoire.")
    try:
        return law_store.transition(version_id, action, user["email"], payload.reason)
    except law_store.LawStoreError as exc:
        raise _bad_request(exc) from exc


# --------------------------------------------------------------------------
# Rôles (super_admin uniquement)
# --------------------------------------------------------------------------
@router.get("/editors")
def editors(user: dict = Depends(super_admin)):
    with get_db() as db:
        rows = db.execute("SELECT id, email, full_name, role FROM users WHERE role = ? "
                          "ORDER BY email", ("legal_editor",)).fetchall()
    return {"editors": [dict(r) for r in rows]}


@router.post("/editors")
def set_role(payload: RoleRequest, user: dict = Depends(super_admin)):
    """Attribue ou retire le rôle legal_editor. Un compte admin / super_admin
    n'est jamais modifié ici (aucune rétrogradation possible)."""
    with get_db() as db:
        row = db.execute("SELECT id, email, role FROM users WHERE lower(email) = lower(?)",
                         (payload.email.strip(),)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Compte introuvable.")
        target = dict(row)
        if target["role"] not in ("user", "legal_editor"):
            raise HTTPException(status_code=400,
                                detail="Ce compte a un rôle d'administration : non modifiable ici.")
        db.execute("UPDATE users SET role = ? WHERE id = ?", (payload.role, target["id"]))
    import logging

    from app.services import audit

    logging.getLogger("xeer.library").info("Rôle de %s : %s → %s (par %s)", target["email"],
                                           target["role"], payload.role, user["email"])
    audit.record("role_change", user=user, target_type="user", target_id=target["id"],
                 details={"from": target["role"], "to": payload.role, "scope": "global"})
    return {"email": target["email"], "role": payload.role}


# --------------------------------------------------------------------------
# Élargissement du corpus (phase 12) : campagnes par domaine
# --------------------------------------------------------------------------
TargetStatus = Literal["wanted", "obtained", "not_available"]


class TargetIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    official_reference: str | None = Field(None, max_length=300)
    issuing_authority: str | None = Field(None, max_length=200)
    notes: str | None = Field(None, max_length=2000)
    status: TargetStatus = "wanted"
    document_pk: int | None = None


class TargetPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    official_reference: str | None = Field(None, max_length=300)
    issuing_authority: str | None = Field(None, max_length=200)
    notes: str | None = Field(None, max_length=2000)
    status: TargetStatus | None = None
    document_pk: int | None = None


def _campaign_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, corpus_campaigns.CampaignError) and "inconnue" in str(exc):
        return HTTPException(status_code=404, detail=str(exc))
    return _bad_request(exc)


def _audit_target(action: str, user: dict, request: Request, target: dict) -> None:
    audit.record("corpus_target_change", user=user, org_from_user=False,
                 target_type="corpus_target", target_id=target["id"],
                 details={"op": action, "campaign": target["campaign"]}, ip=_client_ip(request))


@router.get("/campaigns")
def campaigns_overview(user: dict = Depends(library_user)):
    return corpus_service.overview()


@router.get("/campaigns/{code}")
def campaign_detail(code: str, user: dict = Depends(library_user)):
    try:
        return corpus_service.campaign(code)
    except corpus_campaigns.CampaignError as exc:
        raise _campaign_error(exc) from exc


@router.get("/campaigns/{code}/evaluations")
def campaign_runs(code: str, limit: int = Query(20, ge=1, le=100),
                  user: dict = Depends(library_user)):
    try:
        return {"runs": corpus_service.list_runs(code, limit)}
    except corpus_campaigns.CampaignError as exc:
        raise _campaign_error(exc) from exc


@router.post("/campaigns/{code}/targets", status_code=201)
def add_target(code: str, payload: TargetIn, request: Request,
               user: dict = Depends(library_user)):
    try:
        target = corpus_service.create_target(code, actor=user["email"], **payload.model_dump())
    except corpus_campaigns.CampaignError as exc:
        raise _campaign_error(exc) from exc
    _audit_target("create", user, request, target)
    return target


@router.patch("/targets/{target_id}")
def edit_target(target_id: int, payload: TargetPatch, request: Request,
                user: dict = Depends(library_user)):
    try:
        target = corpus_service.update_target(
            target_id, payload.model_dump(exclude_unset=True), actor=user["email"])
    except (corpus_campaigns.CampaignError, LookupError) as exc:
        raise _campaign_error(exc) from exc
    _audit_target("update", user, request, target)
    return target


@router.delete("/targets/{target_id}")
def remove_target(target_id: int, request: Request, user: dict = Depends(library_user)):
    try:
        target = corpus_service.delete_target(target_id)
    except LookupError as exc:
        raise _campaign_error(exc) from exc
    _audit_target("delete", user, request, target)
    return {"deleted": target["id"]}
