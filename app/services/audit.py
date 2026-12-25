"""Journal d'audit (phase 6) : connexion, consultation, import, export, changement de rôle.

Écriture « au mieux » : une panne du journal ne doit pas empêcher une connexion
ou une réponse, elle est seulement journalisée. Le journal ne contient jamais
le texte d'une question ni le contenu d'un document : identifiants seulement.
"""
import json
import logging

from app.database import get_db, utcnow

log = logging.getLogger("xeer.audit")

ACTIONS = frozenset({
    "login", "login_failed", "consultation", "import", "export", "download", "delete",
    "role_change", "member_added", "member_removed", "invitation_created",
    "invitation_revoked", "invitation_accepted", "organization_created",
    "organization_updated", "contract_analysis", "document_generation", "workspace_change",
    "corpus_target_change", "domain_evaluation", "llm_pricing_change", "email_test",
})
# Actions qu'un client peut déclarer lui-même (export fait dans le navigateur).
CLIENT_ACTIONS = frozenset({"export"})


def record(action: str, *, user: dict | None = None, organization_id: int | None = None,
           target_type: str | None = None, target_id=None, details: dict | None = None,
           ip: str | None = None, org_from_user: bool = True) -> None:
    if action not in ACTIONS:
        raise ValueError(f"Action d'audit inconnue : {action}")
    if organization_id is None and org_from_user and user:
        from app.permissions import membership

        m = membership(user)
        organization_id = m.organization_id if m else None
    try:
        with get_db() as db:
            db.execute(
                "INSERT INTO audit_logs (organization_id, actor_user_id, actor_email, action, "
                "target_type, target_id, details, ip, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (organization_id, (user or {}).get("id"), (user or {}).get("email"), action,
                 target_type, None if target_id is None else str(target_id),
                 json.dumps(details, ensure_ascii=False) if details else None, ip, utcnow()))
    except Exception:  # noqa: BLE001
        log.exception("Journal d'audit indisponible", extra={"action": action})


def query(*, organization_id: int | None, all_orgs: bool = False, action: str | None = None,
          limit: int = 100, before_id: int | None = None) -> list[dict]:
    """organization_id imposé par l'appelant (route), jamais lu du client sauf super_admin."""
    where, params = [], []
    if not all_orgs:
        where.append("organization_id = ?")
        params.append(organization_id)
    if action:
        where.append("action = ?")
        params.append(action)
    if before_id:
        where.append("id < ?")
        params.append(before_id)
    sql = "SELECT * FROM audit_logs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with get_db() as db:
        rows = [dict(r) for r in db.execute(sql, params).fetchall()]
    for r in rows:
        r["details"] = json.loads(r["details"]) if r.get("details") else None
    return rows
