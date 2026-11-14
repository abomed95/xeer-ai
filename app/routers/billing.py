"""Routes de facturation : plans, checkout, confirmation, offres organisation."""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request

from app import config
from app.database import get_db, utcnow
from app.deps import get_current_user
from app.ratelimit import rate_limit
from app.schemas import CheckoutRequest, ConfirmPaymentRequest, OrgLeadRequest
from app.services.accounts import user_out
from app.services.payments import PROVIDER_INFO, get_provider, webhooks

router = APIRouter(prefix="/api/billing", tags=["billing"])
log = logging.getLogger("xeer.billing")


@router.get("/plans")
def list_plans():
    return {
        "plans": [
            {
                "id": "free",
                "name": "Gratuit",
                "price_usd": 0,
                "period": "pour toujours",
                "quota": config.PLANS["free"]["quota"],
                "features": [
                    f"{config.PLANS['free']['quota']} questions par mois",
                    "Réponses avec citations de pages",
                    "Somali · العربية · Français · English",
                ],
            },
            {
                "id": "premium",
                "name": "Premium",
                "price_usd": config.PREMIUM_PRICE_USD,
                "period": "par mois",
                "quota": None,
                "features": [
                    "Questions illimitées",
                    "Mémoire de conversation",
                    "Historique et sources détaillées",
                    "Support prioritaire",
                ],
            },
            {
                "id": "organization",
                "name": "Organisation",
                "price_usd": None,
                "period": "prix négociable",
                "quota": None,
                "features": [
                    "Tarif négocié selon vos besoins",
                    "Comptes multiples pour vos équipes",
                    "Quota personnalisé ou illimité",
                    "Accompagnement dédié",
                ],
            },
        ],
        "providers": PROVIDER_INFO,
    }


@router.post(
    "/checkout",
    # Évite la création en rafale de paiements en attente.
    dependencies=[Depends(rate_limit("checkout", limit=10, window_seconds=600))],
)
def checkout(payload: CheckoutRequest, user: dict = Depends(get_current_user)):
    if payload.plan != "premium":
        raise HTTPException(
            status_code=400,
            detail="Seul le plan Premium est payable en ligne. Pour une offre "
                   "Organisation, contactez-nous via le formulaire dédié.",
        )
    try:
        provider = get_provider(payload.provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    reference = f"XEER-{uuid.uuid4().hex[:12].upper()}"
    payment = {
        "reference": reference,
        "amount_usd": config.PREMIUM_PRICE_USD,
        "plan": "premium",
        "created_at": utcnow(),
    }

    try:
        result = provider.initiate(payment, phone=payload.phone, method=payload.method)
    except RuntimeError as exc:
        # Erreur de configuration (identifiants marchands absents) : le détail
        # sert à l'exploitant, pas au client.
        log.error("Paiement non initié (configuration) : %s", exc,
                  extra={"provider": payload.provider})
        raise HTTPException(
            status_code=503,
            detail="Ce moyen de paiement est momentanément indisponible.",
        )
    except Exception:  # noqa: BLE001 — réseau, délai dépassé, réponse inattendue
        log.exception("Paiement non initié (fournisseur injoignable)",
                      extra={"provider": payload.provider})
        raise HTTPException(
            status_code=502,
            detail="Le fournisseur de paiement ne répond pas. Réessayez dans un instant.",
        )

    with get_db() as db:
        db.execute(
            "INSERT INTO payments (user_id, provider, method, amount_usd, plan, "
            "status, reference, provider_reference, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user["id"], payload.provider, payload.method,
                config.PREMIUM_PRICE_USD, "premium", result["status"],
                reference, result.get("provider_reference", ""), payment["created_at"],
            ),
        )

    if result["status"] == "completed":
        _activate_premium(user["id"], reference)

    return {
        "reference": reference,
        "status": result["status"],
        "amount_usd": config.PREMIUM_PRICE_USD,
        "instructions": result.get("instructions", ""),
        "client_secret": result.get("client_secret"),
        "sandbox": config.PAYMENTS_MODE != "live",
    }


def _activate_premium(user_id: int, reference: str) -> bool:
    """Passe le paiement à « réussi » et prolonge l'abonnement.

    Renvoie False si le paiement était déjà réussi : la clause
    `status != 'completed'` rend l'opération idempotente, même si le callback
    est rejoué ou reçu deux fois en même temps.
    """
    now = datetime.now(timezone.utc)
    with get_db() as db:
        cursor = db.execute(
            "UPDATE payments SET status = 'completed', completed_at = ? "
            "WHERE reference = ? AND status != 'completed'",
            (utcnow(), reference),
        )
        if cursor.rowcount == 0:
            return False

        # Un renouvellement prolonge l'abonnement en cours : repartir de
        # « maintenant » ferait perdre au client les jours déjà payés.
        start = now
        row = db.execute(
            "SELECT plan, plan_expires_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row and row["plan"] == "premium" and row["plan_expires_at"]:
            try:
                current = datetime.fromisoformat(row["plan_expires_at"])
                if current > now:
                    start = current
            except ValueError:
                pass

        expires = (start + timedelta(days=config.SUBSCRIPTION_DAYS)).isoformat()
        db.execute(
            "UPDATE users SET plan = 'premium', plan_expires_at = ? WHERE id = ?",
            (expires, user_id),
        )
    return True


@router.post("/confirm")
def confirm_payment(payload: ConfirmPaymentRequest, user: dict = Depends(get_current_user)):
    """Confirme un paiement en attente (simulation en sandbox ; en live la
    confirmation vient du webhook du fournisseur)."""
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM payments WHERE reference = ? AND user_id = ?",
            (payload.reference, user["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Paiement introuvable.")
    payment = dict(row)

    if payment["status"] == "completed":
        return {"reference": payment["reference"], "status": "completed"}

    if config.PAYMENTS_MODE == "live":
        raise HTTPException(
            status_code=409,
            detail="Paiement en attente de confirmation par le fournisseur.",
        )
    if not config.SANDBOX_CONFIRM_ALLOWED:
        # Paiements simulés hors démonstration : confirmer soi-même offrirait
        # le Premium (quota illimité, donc facture OpenAI ouverte).
        raise HTTPException(
            status_code=409,
            detail="Le paiement en ligne n'est pas encore activé sur cette plateforme.",
        )

    _activate_premium(user["id"], payment["reference"])
    with get_db() as db:
        fresh_user = dict(db.execute(
            "SELECT * FROM users WHERE id = ?", (user["id"],)
        ).fetchone())
    return {
        "reference": payment["reference"],
        "status": "completed",
        "user": user_out(fresh_user),
    }


@router.post(
    "/webhook/{provider_id}",
    # Endpoint public : borne les tentatives de signatures forgées.
    dependencies=[Depends(rate_limit("webhook", limit=120, window_seconds=60))],
)
async def payment_webhook(provider_id: str, request: Request):
    """Callback serveur-à-serveur des fournisseurs (mode live).

    La signature du fournisseur est vérifiée AVANT tout traitement : sans cela,
    n'importe qui pourrait activer un abonnement en postant la référence d'un
    paiement en attente (référence que le client obtient à son checkout).
    """
    if provider_id not in webhooks.PROVIDERS:
        raise HTTPException(status_code=404, detail="Fournisseur inconnu.")

    # Le corps brut est nécessaire : la signature porte sur les octets exacts.
    raw_body = await request.body()
    webhooks.verify(provider_id, raw_body, request.headers)

    try:
        payload = json.loads(raw_body or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Corps JSON invalide.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Corps JSON invalide.")

    event = webhooks.parse_event(provider_id, payload)
    if not event.reference:
        raise HTTPException(status_code=400, detail="Référence manquante.")

    with get_db() as db:
        row = db.execute(
            "SELECT * FROM payments WHERE reference = ? AND provider = ?",
            (event.reference, provider_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Paiement introuvable.")
    payment = dict(row)

    # Les réponses « ignoré » restent en 200 : un code d'erreur ferait rejouer
    # indéfiniment le callback par le fournisseur.
    if event.status == webhooks.FAILED:
        with get_db() as db:
            db.execute(
                "UPDATE payments SET status = 'failed' "
                "WHERE reference = ? AND status = 'pending'",
                (event.reference,),
            )
        return {"ok": True, "status": "failed"}

    if event.status != webhooks.COMPLETED:
        return {"ok": True, "status": "ignored"}

    # Le montant encaissé doit couvrir le prix : sinon un paiement de 0,01 $
    # correctement signé suffirait à activer l'abonnement.
    if event.amount_usd is not None and event.amount_usd + 0.005 < payment["amount_usd"]:
        log.error(
            "Callback de paiement d'un montant insuffisant",
            extra={"provider": provider_id, "reference": event.reference,
                   "recu": event.amount_usd, "attendu": payment["amount_usd"]},
        )
        return {"ok": True, "status": "ignored"}
    if event.currency and event.currency != "USD":
        log.error(
            "Callback de paiement dans une devise inattendue",
            extra={"provider": provider_id, "reference": event.reference,
                   "devise": event.currency},
        )
        return {"ok": True, "status": "ignored"}

    _activate_premium(payment["user_id"], event.reference)
    return {"ok": True, "status": "completed"}


@router.get("/history")
def payment_history(user: dict = Depends(get_current_user)):
    with get_db() as db:
        rows = db.execute(
            "SELECT reference, provider, method, amount_usd, plan, status, "
            "created_at, completed_at FROM payments WHERE user_id = ? "
            "ORDER BY created_at DESC",
            (user["id"],),
        ).fetchall()
    return {"payments": [dict(r) for r in rows]}


@router.post(
    "/org-lead",
    # Formulaire public sans authentification : limite le spam commercial.
    dependencies=[Depends(rate_limit("org_lead", limit=5, window_seconds=3600))],
)
def create_org_lead(payload: OrgLeadRequest):
    """Demande de devis Organisation (prix négociable) — accessible sans compte."""
    with get_db() as db:
        db.execute(
            "INSERT INTO org_leads (name, email, organization, message, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (payload.name.strip(), payload.email.lower().strip(),
             payload.organization.strip(), payload.message.strip(), utcnow()),
        )
    return {
        "message": "Merci ! Notre équipe commerciale vous contactera sous 24 h "
                   "pour établir une offre sur mesure.",
    }
