"""Espace organisations (phase 6) : organisation, membres, invitations, documents
privés, journal d'audit. Toutes les permissions passent par app.permissions.

Règle : l'organisation d'une route membre est celle de l'appartenance du compte
(OrgContext), jamais un identifiant fourni par le client. Les identifiants de
document ou de membre reçus dans l'URL sont TOUJOURS combinés à cette
organisation : un identifiant forgé d'une autre organisation donne 404.
"""
import urllib.parse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, EmailStr, Field

from app import config, permissions, workspaces
from app.deps import get_current_user
from app.orgs import documents as org_documents
from app.orgs import service
from app.permissions import OrgContext, require
from app.ratelimit import _client_ip as client_ip
from app.ratelimit import rate_limit_user
from app.services import audit
from app.services.accounts import get_user_by_email

router = APIRouter(prefix="/api", tags=["organisations"])

CONTENT_TYPES = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8",
                 "md": "text/markdown; charset=utf-8", "html": "text/html; charset=utf-8",
                 "docx": "application/vnd.openxmlformats-officedocument."
                         "wordprocessingml.document"}


def _email_invitation(background: BackgroundTasks, org_id: int, inv: dict, token: str) -> bool:
    """Phase 18 : envoi du lien par email après la réponse, si l'envoi est configuré.
    Le jeton reste en mémoire : seul son hachage est en base, même dans la file d'envoi."""
    from app.notify import outbox

    org = service.get_organization(org_id)
    name = org["name"] if org else "votre organisation"
    row_id = outbox.queue_invitation(invitation=inv, organization=name, token=token)
    if row_id is None:
        return False
    background.add_task(outbox.send_invitation, row_id, invitation=inv, organization=name,
                        token=token)
    return True


def _err(exc: Exception) -> HTTPException:
    return HTTPException(status_code=getattr(exc, "status", 400), detail=str(exc))


# --------------------------------------------------------------------------
# Mon organisation
# --------------------------------------------------------------------------
@router.get("/org")
def my_organization(user: dict = Depends(get_current_user)):
    m = permissions.membership(user)
    docs_ok, docs_reason = org_documents.available()
    if m is None:
        return {"organization": None, "role": None, "super_admin": permissions.is_super_admin(user),
                "permissions": permissions.permissions_of(user)}
    from app.orgs.service import org_questions_used_this_month

    return {
        "organization": {"id": m.organization_id, "name": m.organization_name,
                         "plan_code": m.plan_code,
                         "plan_name": (config.ORG_PLANS.get(m.plan_code) or {}).get("name"),
                         "status": m.status, "monthly_quota": m.monthly_quota,
                         "questions_used": org_questions_used_this_month(m.organization_id),
                         "features": m.features,
                         "workspace": workspaces.public(m.workspace)},
        "role": m.role,
        "email": user["email"],
        "super_admin": permissions.is_super_admin(user),
        "permissions": permissions.permissions_of(user),
        "org_documents_available": docs_ok and bool(m.features.get("org_documents")),
        "org_documents_unavailable_reason": None if docs_ok else docs_reason,
    }


# --------------------------------------------------------------------------
# Membres
# --------------------------------------------------------------------------
class RolePayload(BaseModel):
    role: str = Field(max_length=20)


@router.get("/org/members")
def members(ctx: OrgContext = Depends(require("org.members.list"))):
    return service.list_members(ctx.organization_id)


@router.patch("/org/members/{user_id}")
def change_role(user_id: int, payload: RolePayload, request: Request,
                ctx: OrgContext = Depends(require("org.members.manage"))):
    try:
        old = service.set_member_role(ctx.organization_id, user_id, payload.role)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("role_change", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="user", target_id=user_id,
                 details={"from": old, "to": payload.role}, ip=client_ip(request))
    return {"user_id": user_id, "role": payload.role}


@router.delete("/org/members/{user_id}")
def remove_member(user_id: int, request: Request,
                  ctx: OrgContext = Depends(require("org.members.manage"))):
    try:
        service.remove_member(ctx.organization_id, user_id)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("member_removed", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="user", target_id=user_id, ip=client_ip(request))
    return {"removed": user_id}


# --------------------------------------------------------------------------
# Invitations
# --------------------------------------------------------------------------
class InvitationPayload(BaseModel):
    email: EmailStr
    role: str = Field(default="member", max_length=20)


class AcceptPayload(BaseModel):
    token: str = Field(min_length=10, max_length=200)


@router.get("/org/invitations")
def invitations(ctx: OrgContext = Depends(require("org.invitations.manage"))):
    return service.list_invitations(ctx.organization_id)


@router.post("/org/invitations", status_code=201,
             dependencies=[Depends(rate_limit_user("org_invite", 50, 3600))])
def invite(payload: InvitationPayload, request: Request, background: BackgroundTasks,
           ctx: OrgContext = Depends(require("org.invitations.manage"))):
    try:
        inv, token = service.create_invitation(ctx.organization_id, payload.email, payload.role,
                                               actor=ctx.user["email"])
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("invitation_created", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="invitation", target_id=inv["id"],
                 details={"email": inv["email"], "role": inv["role"]}, ip=client_ip(request))
    # Le lien est rendu UNE fois à l'org_admin, qui peut le transmettre. Phase 18 :
    # si l'envoi d'emails est configuré, il part aussi par email (jamais stocké).
    return {**inv, "token": token, "accept_path": f"/app.html#invitation={token}",
            "email_queued": _email_invitation(background, ctx.organization_id, inv, token)}


@router.delete("/org/invitations/{invitation_id}")
def revoke(invitation_id: int, request: Request,
           ctx: OrgContext = Depends(require("org.invitations.manage"))):
    try:
        service.revoke_invitation(ctx.organization_id, invitation_id)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("invitation_revoked", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="invitation", target_id=invitation_id, ip=client_ip(request))
    return {"revoked": invitation_id}


@router.post("/org/invitations/accept",
             dependencies=[Depends(rate_limit_user("org_invite_accept", 10, 600))])
def accept(payload: AcceptPayload, request: Request, user: dict = Depends(get_current_user)):
    try:
        inv = service.accept_invitation(payload.token, user)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("invitation_accepted", user=user, organization_id=inv["organization_id"],
                 target_type="invitation", target_id=inv["id"], details={"role": inv["role"]},
                 ip=client_ip(request))
    return {"organization_id": inv["organization_id"], "role": inv["role"]}


# --------------------------------------------------------------------------
# Documents privés
# --------------------------------------------------------------------------
@router.get("/org/documents")
def list_documents(ctx: OrgContext = Depends(require("org.documents.list"))):
    try:
        return org_documents.list_documents(ctx.organization_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc


@router.get("/org/documents/{document_id}")
def get_document(document_id: int, ctx: OrgContext = Depends(require("org.documents.list"))):
    try:
        doc = org_documents.get_document(ctx.organization_id, document_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc
    if doc is None:
        raise HTTPException(status_code=404, detail="Document introuvable.")
    return doc


@router.get("/org/documents/{document_id}/download")
def download(document_id: int, request: Request,
             ctx: OrgContext = Depends(require("org.documents.download"))):
    try:
        meta, data = org_documents.download(ctx.organization_id, document_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc
    audit.record("download", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="org_document", target_id=document_id, ip=client_ip(request))
    name = urllib.parse.quote(meta["original_filename"])
    return Response(content=data,
                    media_type=CONTENT_TYPES.get(meta["file_format"], "application/octet-stream"),
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}",
                             "Cache-Control": "private, no-store",
                             "X-Content-Type-Options": "nosniff",
                             # Fichier client (HTML possible) : jamais exécuté sous notre origine.
                             "Content-Security-Policy": "sandbox; default-src 'none'"})


@router.post("/org/documents", status_code=201,
             dependencies=[Depends(rate_limit_user("org_upload", 30, 3600))])
async def upload(request: Request, title: str = Query(..., min_length=1, max_length=500),
                 allow_ocr: bool = Query(True),
                 ctx: OrgContext = Depends(require("org.documents.upload"))):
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
    try:
        doc = await run_in_threadpool(
            org_documents.upload, ctx.organization_id, filename=filename, data=b"".join(chunks),
            title=title, actor=ctx.user["email"], allow_ocr=allow_ocr)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc
    audit.record("import", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="org_document", target_id=doc["id"],
                 details={"filename": filename, "chunks": doc["chunk_count"],
                          "flagged_chunks": doc["flagged_chunks"]}, ip=client_ip(request))
    return doc


@router.delete("/org/documents/{document_id}")
def delete_document(document_id: int, request: Request,
                    ctx: OrgContext = Depends(require("org.documents.delete"))):
    try:
        doc = org_documents.delete(ctx.organization_id, document_id)
    except org_documents.OrgDocumentError as exc:
        raise _err(exc) from exc
    audit.record("delete", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="org_document", target_id=document_id,
                 details={"filename": doc["original_filename"]}, ip=client_ip(request))
    return {"deleted": document_id}


# --------------------------------------------------------------------------
# Journal d'audit
# --------------------------------------------------------------------------
class ExportEvent(BaseModel):
    action: str = Field(max_length=20)
    conversation_id: str | None = Field(default=None, max_length=64)
    message_id: int | None = None
    analysis_id: int | None = None      # export d'une analyse de contrat (phase 7)
    format: str = Field(default="pdf", max_length=10)


@router.get("/audit-logs")
def audit_logs(organization_id: int | None = Query(None), action: str | None = Query(None),
               limit: int = Query(100, ge=1, le=500), before_id: int | None = Query(None),
               user: dict = Depends(get_current_user)):
    """org_admin : SON organisation (paramètre organization_id ignoré s'il diffère : 403).
    super_admin : toutes, ou celle demandée."""
    if permissions.is_super_admin(user):
        return audit.query(organization_id=organization_id, all_orgs=organization_id is None,
                           action=action, limit=limit, before_id=before_id)
    m = permissions.membership(user)
    if m is None or not permissions.org_allows(m, "org.audit.view"):
        raise HTTPException(status_code=403, detail="Journal réservé aux administrateurs.")
    if organization_id is not None and organization_id != m.organization_id:
        raise HTTPException(status_code=403, detail="Journal réservé à votre organisation.")
    return audit.query(organization_id=m.organization_id, action=action, limit=limit,
                       before_id=before_id)


@router.get("/org/usage")
def org_usage(days: int = Query(30, ge=1, le=366),
              ctx: OrgContext = Depends(require("org.usage.view"))):
    """Appels LLM de l'organisation (volumes et jetons, sans coût : les tarifs de la
    plateforme ne regardent pas les clients)."""
    from app.services import llm_usage

    data = llm_usage.summary(days, organization_id=ctx.organization_id, with_costs=False)
    data.pop("by_organization", None)
    data.pop("by_model", None)
    data["note"] = ("Appels aux modèles de langage faits pour votre organisation. Les jetons ne "
                    "sont connus que pour certains moteurs.")
    return data


@router.post("/audit-logs/events", status_code=204,
             dependencies=[Depends(rate_limit_user("audit_client_event", 60, 60))])
def client_event(payload: ExportEvent, request: Request, user: dict = Depends(get_current_user)):
    """Export fait dans le navigateur (PDF d'une réponse ou d'une consultation)."""
    if payload.action not in audit.CLIENT_ACTIONS:
        raise HTTPException(status_code=400, detail="Action non journalisable par le client.")
    # La cible doit appartenir à l'appelant : sinon, n'importe qui pourrait inscrire
    # au journal l'export d'une conversation ou d'une analyse qui n'est pas la sienne.
    if payload.analysis_id is not None:
        from app.contracts import service as contracts_service

        m = permissions.membership(user)
        try:
            found = m is not None and contracts_service.get(m.organization_id,
                                                            payload.analysis_id) is not None
        except org_documents.OrgDocumentError:
            found = False
        if not found:
            raise HTTPException(status_code=404, detail="Analyse introuvable.")
        target_type, target_id = "contract_analysis", payload.analysis_id
    else:
        if payload.conversation_id is not None:
            from app.services.conversations import get_conversation

            if get_conversation(payload.conversation_id, user["id"]) is None:
                raise HTTPException(status_code=404, detail="Conversation introuvable.")
        target_type, target_id = "conversation", payload.conversation_id
    audit.record(payload.action, user=user, target_type=target_type, target_id=target_id,
                 details={"message_id": payload.message_id, "format": payload.format},
                 ip=client_ip(request))
    return Response(status_code=204)


# --------------------------------------------------------------------------
# Administration AMD Digital (super_admin)
# --------------------------------------------------------------------------
class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    plan_code: str = Field(default="organization", max_length=40)
    monthly_quota: int | None = Field(default=None, ge=1, le=10_000_000)
    admin_email: EmailStr | None = None


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    plan_code: str | None = Field(default=None, max_length=40)
    monthly_quota: int | None = Field(default=None, ge=1, le=10_000_000)
    clear_quota: bool = False
    status: str | None = Field(default=None, max_length=20)
    workspace: str | None = Field(default=None, max_length=40)


class WorkspaceIn(BaseModel):
    workspace: str = Field(max_length=40)


class MemberAdd(BaseModel):
    email: EmailStr
    role: str = Field(default="member", max_length=20)


def super_admin(user: dict = Depends(get_current_user)) -> dict:
    return permissions.require_super_admin_user(user)


# --------------------------------------------------------------------------
# Espaces (préréglages, phase 9)
# --------------------------------------------------------------------------
@router.get("/workspaces")
def list_workspaces(_: dict = Depends(get_current_user)):
    """Catalogue des espaces (libellés, domaines, modèles) : aucun texte de prompt."""
    return workspaces.catalog()


@router.put("/org/workspace")
def set_workspace(payload: WorkspaceIn, request: Request,
                  ctx: OrgContext = Depends(require("org.workspace.manage"))):
    before = ctx.membership.workspace if ctx.membership else None
    try:
        service.update_organization(ctx.organization_id, workspace=payload.workspace)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("workspace_change", user=ctx.user, organization_id=ctx.organization_id,
                 target_type="organization", target_id=ctx.organization_id,
                 details={"from": before, "to": payload.workspace}, ip=client_ip(request))
    return workspaces.public(payload.workspace)


@router.get("/admin/org-plans")
def org_plans(_: dict = Depends(super_admin)):
    return config.ORG_PLANS


@router.get("/admin/organizations")
def list_orgs(_: dict = Depends(super_admin)):
    return service.list_organizations()


@router.post("/admin/organizations", status_code=201)
def create_org(payload: OrgCreate, request: Request, background: BackgroundTasks,
               user: dict = Depends(super_admin)):
    admin_user = get_user_by_email(str(payload.admin_email)) if payload.admin_email else None
    invitation = None
    try:
        org = service.create_organization(payload.name, plan_code=payload.plan_code,
                                          monthly_quota=payload.monthly_quota,
                                          actor=user["email"])
        if admin_user:
            service.add_member(org["id"], admin_user["id"], "org_admin", actor=user["email"])
        elif payload.admin_email:
            # Futur administrateur sans compte : invitation (lien rendu une fois).
            inv, token = service.create_invitation(org["id"], str(payload.admin_email),
                                                   "org_admin", actor=user["email"])
            invitation = {**inv, "token": token, "accept_path": f"/app.html#invitation={token}",
                          "email_queued": _email_invitation(background, org["id"], inv, token)}
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("organization_created", user=user, organization_id=org["id"],
                 org_from_user=False, target_type="organization", target_id=org["id"],
                 details={"plan_code": org["plan_code"]}, ip=client_ip(request))
    if invitation:
        audit.record("invitation_created", user=user, organization_id=org["id"],
                     org_from_user=False, target_type="invitation", target_id=invitation["id"],
                     details={"email": invitation["email"], "role": "org_admin"},
                     ip=client_ip(request))
        return {**org, "admin_invitation": invitation}
    return org


@router.patch("/admin/organizations/{org_id}")
def update_org(org_id: int, payload: OrgUpdate, request: Request,
               user: dict = Depends(super_admin)):
    try:
        org = service.update_organization(org_id, name=payload.name, plan_code=payload.plan_code,
                                          monthly_quota=payload.monthly_quota,
                                          clear_quota=payload.clear_quota, status=payload.status,
                                          workspace=payload.workspace)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("organization_updated", user=user, organization_id=org_id, org_from_user=False,
                 target_type="organization", target_id=org_id,
                 details=payload.model_dump(exclude_none=True), ip=client_ip(request))
    return org


@router.get("/admin/organizations/{org_id}/members")
def org_members(org_id: int, _: dict = Depends(super_admin)):
    if service.get_organization(org_id) is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")
    return service.list_members(org_id)


@router.post("/admin/organizations/{org_id}/members", status_code=201)
def add_org_member(org_id: int, payload: MemberAdd, request: Request,
                   user: dict = Depends(super_admin)):
    target = get_user_by_email(str(payload.email))
    if target is None:
        raise HTTPException(status_code=404, detail="Aucun compte avec cet email.")
    try:
        service.add_member(org_id, target["id"], payload.role, actor=user["email"])
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("member_added", user=user, organization_id=org_id, org_from_user=False,
                 target_type="user", target_id=target["id"], details={"role": payload.role},
                 ip=client_ip(request))
    return {"user_id": target["id"], "role": payload.role}


@router.post("/admin/organizations/{org_id}/invitations", status_code=201)
def admin_invite(org_id: int, payload: InvitationPayload, request: Request,
                 background: BackgroundTasks, user: dict = Depends(super_admin)):
    """Inviter une personne SANS compte (typiquement le futur org_admin).

    Comme pour l'org_admin : le lien est rendu une seule fois et seul son hachage
    est stocké ; il part aussi par email si l'envoi est configuré (phase 18).
    """
    if service.get_organization(org_id) is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable.")
    try:
        inv, token = service.create_invitation(org_id, payload.email, payload.role,
                                               actor=user["email"])
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("invitation_created", user=user, organization_id=org_id, org_from_user=False,
                 target_type="invitation", target_id=inv["id"],
                 details={"email": inv["email"], "role": inv["role"]}, ip=client_ip(request))
    return {**inv, "token": token, "accept_path": f"/app.html#invitation={token}",
            "email_queued": _email_invitation(background, org_id, inv, token)}


@router.patch("/admin/organizations/{org_id}/members/{user_id}")
def admin_change_role(org_id: int, user_id: int, payload: RolePayload, request: Request,
                      user: dict = Depends(super_admin)):
    try:
        old = service.set_member_role(org_id, user_id, payload.role)
    except service.OrgError as exc:
        raise _err(exc) from exc
    audit.record("role_change", user=user, organization_id=org_id, org_from_user=False,
                 target_type="user", target_id=user_id,
                 details={"from": old, "to": payload.role}, ip=client_ip(request))
    return {"user_id": user_id, "role": payload.role}
