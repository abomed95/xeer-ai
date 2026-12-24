"""Organisations, membres, invitations, quota partagé (phase 6).

SQL brut, SQLite et PostgreSQL. Les identifiants d'organisation reçus ici
viennent TOUJOURS de l'appartenance (permissions.membership) ou d'une route
super_admin, jamais du corps d'une requête d'un membre.
"""
import hashlib
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone

from app import config
from app.database import get_db, utcnow
from app.permissions import ORG_ROLES


class OrgError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "organisation"


def _check_role(role: str) -> None:
    if role not in ORG_ROLES:
        raise OrgError(f"Rôle inconnu : « {role} ». Rôles : {', '.join(ORG_ROLES)}.")


def _check_plan(plan_code: str) -> None:
    if plan_code not in config.ORG_PLANS:
        raise OrgError(f"Offre inconnue : « {plan_code} ».")


# --- Organisations ---------------------------------------------------------
def create_organization(name: str, *, plan_code: str = "organization",
                        monthly_quota: int | None = None, actor: str) -> dict:
    name = name.strip()
    if not name:
        raise OrgError("Nom d'organisation vide.")
    _check_plan(plan_code)
    with get_db() as db:
        base = slug = slugify(name)
        n = 2
        while db.execute("SELECT 1 AS x FROM organizations WHERE slug = ?", (slug,)).fetchone():
            slug, n = f"{base}-{n}", n + 1
        cur = db.execute(
            "INSERT INTO organizations (name, slug, plan_code, monthly_quota, created_by, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (name, slug, plan_code, monthly_quota, actor, utcnow()))
        org_id = cur.lastrowid
    return get_organization(org_id)


def get_organization(org_id: int) -> dict | None:
    with get_db() as db:
        row = db.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return dict(row) if row else None


def list_organizations() -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT o.*, (SELECT COUNT(*) FROM organization_members m "
            "WHERE m.organization_id = o.id) AS member_count FROM organizations o "
            "ORDER BY o.id").fetchall()
        orgs = [dict(r) for r in rows]
        # Administrateurs actuels et invitations d'administrateur en attente : le
        # super_admin voit d'un coup d'œil les organisations sans administrateur.
        admins = db.execute(
            "SELECT m.organization_id, u.email FROM organization_members m "
            "JOIN users u ON u.id = m.user_id WHERE m.role = 'org_admin' "
            "ORDER BY u.email").fetchall()
        pending = db.execute(
            "SELECT organization_id, email FROM organization_invitations WHERE role = 'org_admin' "
            "AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > ? ORDER BY email",
            (utcnow(),)).fetchall()
    for o in orgs:
        o["admins"] = [dict(a)["email"] for a in admins if dict(a)["organization_id"] == o["id"]]
        o["pending_admin_invitations"] = [dict(p)["email"] for p in pending
                                          if dict(p)["organization_id"] == o["id"]]
    return orgs


def update_organization(org_id: int, *, plan_code: str | None = None,
                        monthly_quota: int | None = None, clear_quota: bool = False,
                        status: str | None = None, name: str | None = None,
                        workspace: str | None = None) -> dict:
    org = get_organization(org_id)
    if org is None:
        raise OrgError("Organisation introuvable.", 404)
    if plan_code is not None:
        _check_plan(plan_code)
    if status is not None and status not in ("active", "suspended"):
        raise OrgError("Statut inconnu.")
    if workspace is not None:
        from app import workspaces

        try:
            workspaces.check(workspace)
        except workspaces.WorkspaceError as exc:
            raise OrgError(str(exc)) from exc
    quota = None if clear_quota else (monthly_quota if monthly_quota is not None
                                      else org["monthly_quota"])
    with get_db() as db:
        db.execute(
            "UPDATE organizations SET name = ?, plan_code = ?, monthly_quota = ?, status = ?, "
            "workspace = ? WHERE id = ?",
            ((name or org["name"]).strip(), plan_code or org["plan_code"], quota,
             status or org["status"], workspace or org.get("workspace") or "general", org_id))
    return get_organization(org_id)


# --- Membres ---------------------------------------------------------------
def list_members(org_id: int) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT m.user_id, m.role, m.created_at, u.email, u.full_name "
            "FROM organization_members m JOIN users u ON u.id = m.user_id "
            "WHERE m.organization_id = ? ORDER BY m.id", (org_id,)).fetchall()
    return [dict(r) for r in rows]


def member_role(org_id: int, user_id: int) -> str | None:
    with get_db() as db:
        row = db.execute("SELECT role FROM organization_members WHERE organization_id = ? "
                         "AND user_id = ?", (org_id, user_id)).fetchone()
    return dict(row)["role"] if row else None


def _admin_count(db, org_id: int) -> int:
    return dict(db.execute("SELECT COUNT(*) AS n FROM organization_members WHERE "
                           "organization_id = ? AND role = 'org_admin'", (org_id,)
                           ).fetchone())["n"]


def add_member(org_id: int, user_id: int, role: str, *, actor: str) -> None:
    _check_role(role)
    if get_organization(org_id) is None:
        raise OrgError("Organisation introuvable.", 404)
    with get_db() as db:
        existing = db.execute("SELECT organization_id FROM organization_members WHERE "
                              "user_id = ?", (user_id,)).fetchone()
        if existing:
            if dict(existing)["organization_id"] == org_id:
                raise OrgError("Ce compte est déjà membre de l'organisation.", 409)
            raise OrgError("Ce compte appartient déjà à une autre organisation.", 409)
        db.execute("INSERT INTO organization_members (organization_id, user_id, role, "
                   "invited_by, created_at) VALUES (?, ?, ?, ?, ?)",
                   (org_id, user_id, role, actor, utcnow()))


def set_member_role(org_id: int, user_id: int, role: str) -> str:
    """Nouveau rôle ; renvoie l'ancien. Une organisation garde au moins un org_admin."""
    _check_role(role)
    with get_db() as db:
        row = db.execute("SELECT role FROM organization_members WHERE organization_id = ? "
                         "AND user_id = ?", (org_id, user_id)).fetchone()
        if row is None:
            raise OrgError("Membre introuvable dans cette organisation.", 404)
        old = dict(row)["role"]
        if old == "org_admin" and role != "org_admin" and _admin_count(db, org_id) <= 1:
            raise OrgError("L'organisation doit garder au moins un administrateur.", 409)
        db.execute("UPDATE organization_members SET role = ? WHERE organization_id = ? "
                   "AND user_id = ?", (role, org_id, user_id))
    return old


def remove_member(org_id: int, user_id: int) -> None:
    with get_db() as db:
        row = db.execute("SELECT role FROM organization_members WHERE organization_id = ? "
                         "AND user_id = ?", (org_id, user_id)).fetchone()
        if row is None:
            raise OrgError("Membre introuvable dans cette organisation.", 404)
        if dict(row)["role"] == "org_admin" and _admin_count(db, org_id) <= 1:
            raise OrgError("L'organisation doit garder au moins un administrateur.", 409)
        # Seul le lien d'appartenance est supprimé : le compte, ses conversations
        # et son historique restent intacts.
        db.execute("DELETE FROM organization_members WHERE organization_id = ? AND user_id = ?",
                   (org_id, user_id))


# --- Invitations -----------------------------------------------------------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_invitation(org_id: int, email: str, role: str, *, actor: str) -> tuple[dict, str]:
    """Invitation + jeton EN CLAIR (rendu une seule fois ; seul son hachage est stocké)."""
    _check_role(role)
    email = email.strip().lower()
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=config.ORG_INVITATION_DAYS)).isoformat()
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO organization_invitations (organization_id, email, role, token_hash, "
            "expires_at, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (org_id, email, role, _hash_token(token), expires, actor, utcnow()))
        inv_id = cur.lastrowid
    return get_invitation(org_id, inv_id), token


def get_invitation(org_id: int, inv_id: int) -> dict | None:
    with get_db() as db:
        row = db.execute(
            "SELECT id, organization_id, email, role, expires_at, created_by, created_at, "
            "accepted_at, revoked_at FROM organization_invitations WHERE id = ? "
            "AND organization_id = ?", (inv_id, org_id)).fetchone()
    return dict(row) if row else None


def list_invitations(org_id: int) -> list[dict]:
    with get_db() as db:
        rows = db.execute(
            "SELECT id, organization_id, email, role, expires_at, created_by, created_at, "
            "accepted_at, revoked_at FROM organization_invitations WHERE organization_id = ? "
            "ORDER BY id DESC", (org_id,)).fetchall()
    return [dict(r) for r in rows]


def revoke_invitation(org_id: int, inv_id: int) -> None:
    inv = get_invitation(org_id, inv_id)   # filtrée par organisation : 404 sinon
    if inv is None:
        raise OrgError("Invitation introuvable.", 404)
    if inv["accepted_at"]:
        raise OrgError("Invitation déjà acceptée.", 409)
    with get_db() as db:
        db.execute("UPDATE organization_invitations SET revoked_at = ? WHERE id = ? "
                   "AND organization_id = ?", (utcnow(), inv_id, org_id))


def accept_invitation(token: str, user: dict) -> dict:
    with get_db() as db:
        row = db.execute("SELECT * FROM organization_invitations WHERE token_hash = ?",
                         (_hash_token(token.strip()),)).fetchone()
    inv = dict(row) if row else None
    # Même message pour un jeton inconnu, révoqué, expiré ou destiné à un autre
    # email : rien n'indique qu'une invitation existe.
    invalid = OrgError("Invitation invalide ou expirée.", 404)
    if inv is None or inv["revoked_at"] or inv["accepted_at"]:
        raise invalid
    if datetime.fromisoformat(inv["expires_at"]) < datetime.now(timezone.utc):
        raise invalid
    if inv["email"] != user["email"].strip().lower():
        raise invalid
    add_member(inv["organization_id"], user["id"], inv["role"], actor=f"invitation:{inv['id']}")
    with get_db() as db:
        db.execute("UPDATE organization_invitations SET accepted_at = ?, accepted_by = ? "
                   "WHERE id = ?", (utcnow(), user["id"], inv["id"]))
    return inv


# --- Quota partagé ---------------------------------------------------------
def org_questions_used_this_month(org_id: int) -> int:
    """Questions (pondérées) de TOUS les membres actuels de l'organisation ce mois-ci."""
    month_prefix = datetime.now(timezone.utc).strftime("%Y-%m")
    with get_db() as db:
        row = db.execute(
            "SELECT COALESCE(SUM(q.llm_calls), 0) AS n FROM questions_log q "
            "JOIN organization_members m ON m.user_id = q.user_id "
            "WHERE m.organization_id = ? AND q.created_at LIKE ?",
            (org_id, f"{month_prefix}%")).fetchone()
    return int(dict(row)["n"])
