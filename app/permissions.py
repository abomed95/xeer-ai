"""Rôles et permissions : LE module unique (phase 6).

Cinq rôles en v1, pas plus :

  super_admin   AMD Digital. Rôle global (users.role) ; le rôle historique
                « admin » en est l'équivalent et n'est pas renommé (aucun compte
                n'est réécrit).
  org_admin     administre SON organisation : membres, invitations, rôles,
                documents privés, journal d'audit.
  legal_editor  bibliothèque et validation. Rôle global (users.role, phase 4)
                pour le corpus public ; rôle d'organisation pour les documents
                privés de son organisation.
  member        pose des questions, peut inclure les documents de son
                organisation dans le moteur Droit.
  read_only     consulte (documents de l'organisation, ses conversations) ;
                ne pose pas de question (ne consomme pas de quota) et n'importe rien.

Les comptes sans organisation gardent le comportement d'avant (rôle global
« user ») : ils posent des questions sur le corpus public.

Règle : l'organisation d'une requête vient TOUJOURS de l'appartenance de
l'utilisateur, lue en base côté serveur, jamais d'un paramètre client. Seul le
super_admin peut viser une autre organisation, explicitement.
"""
from dataclasses import dataclass, field

from fastapi import Depends, HTTPException

from app import config
from app.database import get_db

SUPER_ADMIN_ROLES_ORDERED = ("admin", "super_admin")
GLOBAL_LIBRARY_ROLES_ORDERED = SUPER_ADMIN_ROLES_ORDERED + ("legal_editor",)
SUPER_ADMIN_ROLES = frozenset(SUPER_ADMIN_ROLES_ORDERED)
GLOBAL_LIBRARY_ROLES = frozenset(GLOBAL_LIBRARY_ROLES_ORDERED)
ORG_ROLES = ("org_admin", "legal_editor", "member", "read_only")

# action -> rôles d'ORGANISATION autorisés (le super_admin passe partout).
ORG_PERMISSIONS: dict[str, frozenset[str]] = {
    "org.view": frozenset(ORG_ROLES),
    "org.members.list": frozenset({"org_admin"}),
    "org.members.manage": frozenset({"org_admin"}),
    "org.invitations.manage": frozenset({"org_admin"}),
    "org.audit.view": frozenset({"org_admin"}),
    "org.documents.list": frozenset(ORG_ROLES),
    "org.documents.download": frozenset(ORG_ROLES),
    "org.documents.upload": frozenset({"org_admin", "legal_editor"}),
    "org.documents.delete": frozenset({"org_admin", "legal_editor"}),
    "org.documents.search": frozenset({"org_admin", "legal_editor", "member"}),
    "chat.ask": frozenset({"org_admin", "legal_editor", "member"}),
    # Analyse de contrats (phase 7) : lancer consomme du quota ; consulter non.
    "contracts.analyze": frozenset({"org_admin", "legal_editor", "member"}),
    "contracts.view": frozenset(ORG_ROLES),
    # Génération documentaire (phase 8).
    "drafting.generate": frozenset({"org_admin", "legal_editor", "member"}),
    "drafting.view": frozenset(ORG_ROLES),
    # Espace (préréglage) de l'organisation (phase 9) : sans incidence sur l'offre.
    "org.workspace.manage": frozenset({"org_admin"}),
    # Suivi des appels LLM (phase 16) : volumes de SON organisation, sans coût.
    "org.usage.view": frozenset({"org_admin"}),
}
# Fonctionnalité de l'offre requise par une action (config.ORG_PLANS).
ACTION_FEATURES = {
    "org.documents.list": "org_documents",
    "org.documents.download": "org_documents",
    "org.documents.upload": "org_documents",
    "org.documents.delete": "org_documents",
    "org.documents.search": "org_documents",
    "org.audit.view": "audit_logs",
    "contracts.analyze": "contract_analysis",
    "contracts.view": "contract_analysis",
    "drafting.generate": "document_generation",
    "drafting.view": "document_generation",
}


@dataclass
class Membership:
    organization_id: int
    role: str
    organization_name: str
    plan_code: str
    monthly_quota: int | None
    status: str
    features: dict = field(default_factory=dict)
    workspace: str = "general"       # préréglage de l'organisation (phase 9)


def is_super_admin(user: dict | None) -> bool:
    return bool(user) and user.get("role") in SUPER_ADMIN_ROLES


def is_global_library_editor(user: dict | None) -> bool:
    return bool(user) and user.get("role") in GLOBAL_LIBRARY_ROLES


def plan_features(plan_code: str) -> dict:
    return dict((config.ORG_PLANS.get(plan_code) or {}).get("features") or {})


def membership(user: dict | None) -> Membership | None:
    """Appartenance lue en base (jamais transmise par le client)."""
    if not user:
        return None
    try:
        with get_db() as db:
            row = db.execute(
                "SELECT m.organization_id, m.role, o.name, o.plan_code, o.monthly_quota, o.status, "
                "o.workspace "
                "FROM organization_members m JOIN organizations o ON o.id = m.organization_id "
                "WHERE m.user_id = ?", (user["id"],)).fetchone()
    except Exception:  # noqa: BLE001 — tables absentes (base non migrée) : aucune organisation
        return None
    if row is None:
        return None
    r = dict(row)
    return Membership(organization_id=r["organization_id"], role=r["role"],
                      organization_name=r["name"], plan_code=r["plan_code"],
                      monthly_quota=r["monthly_quota"], status=r["status"],
                      features=plan_features(r["plan_code"]),
                      workspace=r.get("workspace") or "general")


def org_allows(m: Membership | None, action: str) -> bool:
    """Le rôle d'organisation et l'offre permettent-ils l'action ?"""
    if m is None or m.status != "active":
        return False
    if m.role not in ORG_PERMISSIONS.get(action, frozenset()):
        return False
    feature = ACTION_FEATURES.get(action)
    return feature is None or bool(m.features.get(feature))


def can(user: dict, action: str, organization_id: int | None = None) -> bool:
    """Vrai si `user` peut faire `action` sur l'organisation visée.

    Sans organisation visée : celle de l'utilisateur. Un utilisateur d'une
    organisation ne peut JAMAIS agir sur une autre ; seul le super_admin le peut.
    """
    if is_super_admin(user):
        return True
    m = membership(user)
    if m is None:
        # Compte sans organisation : seules les questions sur le corpus public.
        return action == "chat.ask" and organization_id is None
    if organization_id is not None and organization_id != m.organization_id:
        return False
    return org_allows(m, action)


def permissions_of(user: dict) -> list[str]:
    m = membership(user)
    return sorted(a for a in ORG_PERMISSIONS
                  if is_super_admin(user) or (m is not None and org_allows(m, a))
                  or (m is None and a == "chat.ask"))


@dataclass
class OrgContext:
    user: dict
    organization_id: int
    role: str
    membership: Membership | None


def require(action: str):
    """Dépendance FastAPI : l'utilisateur doit pouvoir faire `action` sur SON organisation.

    L'organisation est celle de l'appartenance. Un super_admin sans
    organisation passe par les routes /api/admin/organizations/{id}/...
    """
    from app.deps import get_current_user

    def dependency(user: dict = Depends(get_current_user)) -> OrgContext:
        m = membership(user)
        if m is None:
            raise HTTPException(status_code=403,
                                detail="Votre compte n'est rattaché à aucune organisation.")
        if m.status != "active":
            raise HTTPException(status_code=403, detail="Organisation suspendue.")
        if not (is_super_admin(user) or org_allows(m, action)):
            feature = ACTION_FEATURES.get(action)
            if feature and m.role in ORG_PERMISSIONS.get(action, ()) and \
                    not m.features.get(feature):
                raise HTTPException(status_code=403,
                                    detail="Fonctionnalité non incluse dans l'offre de "
                                           "votre organisation.")
            raise HTTPException(status_code=403, detail="Action non autorisée pour votre rôle.")
        return OrgContext(user=user, organization_id=m.organization_id, role=m.role,
                          membership=m)

    return dependency


def require_super_admin_user(user: dict) -> dict:
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Accès administrateur requis.")
    return user
