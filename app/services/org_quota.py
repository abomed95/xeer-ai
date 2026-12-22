"""Réservation de quota pour les travaux d'organisation (analyse, rédaction).

Mêmes règles que chat_flow : quota individuel (sauf compte couvert par
l'organisation), quota mensuel partagé de l'organisation, plafond quotidien.
Le poids est le nombre d'appels LLM prévus ; l'appelant l'ajuste ensuite
(set_question_weight) ou le rend (release_question) en cas d'échec.
"""
from fastapi import HTTPException

from app import config
from app.permissions import OrgContext
from app.services.accounts import (
    effective_plan,
    log_question,
    questions_used_this_month,
    questions_used_today,
    quota_for,
    release_question,
)


def reserve(ctx: OrgContext, label: str, weight: int, what: str) -> int:
    """Réserve `weight` unités sous l'intitulé `label` ; `what` sert aux messages (402)."""
    user, member = ctx.user, ctx.membership
    quota = quota_for(user)
    if member is not None and effective_plan(user) != "organization":
        quota = None   # compte couvert par l'organisation (voir chat_flow)
    reservation = log_question(user["id"], label, weight)
    if quota is not None and questions_used_this_month(user["id"]) > quota:
        release_question(reservation)
        raise HTTPException(status_code=402, detail=(
            f"{what} compte pour {weight} question(s) et votre quota "
            f"({quota} questions/mois) ne le permet plus."))
    if member is not None and member.monthly_quota is not None:
        from app.orgs.service import org_questions_used_this_month

        if org_questions_used_this_month(member.organization_id) > member.monthly_quota:
            release_question(reservation)
            raise HTTPException(status_code=402, detail=(
                f"{what} compte pour {weight} question(s) : quota mensuel de "
                f"votre organisation ({member.monthly_quota}) insuffisant."))
    if questions_used_today(user["id"]) > config.DAILY_QUESTION_CAP:
        release_question(reservation)
        raise HTTPException(status_code=429, detail=(
            f"Limite quotidienne atteinte ({config.DAILY_QUESTION_CAP} questions par jour)."))
    return reservation
