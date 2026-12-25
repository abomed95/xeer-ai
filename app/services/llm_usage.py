"""Suivi des appels LLM (phase 16) : journal d'usage, tarifs saisis, estimation de coût.

Principes :
- un appel LLM = une ligne de `llm_usage_events`, écrite APRÈS l'appel, jamais
  bloquante (une panne d'écriture se journalise et la réponse part quand même) ;
- aucun texte (question, passages, réponse) n'est enregistré : moteur,
  fournisseur, modèle, jetons, durée, statut, compte et organisation seulement ;
- jetons = ceux que le fournisseur renvoie. Inconnus (NULL) pour le moteur Xeer,
  dont l'appel OpenAI (app/services/rag.py) n'est pas modifié, et pour les
  réponses en flux : ils ne sont jamais estimés ;
- coût = estimation à partir des tarifs SAISIS par un super_admin
  (`llm_pricing`), dans la devise saisie. Sans tarif, le coût est « non
  estimé » : aucun prix n'est inventé ni pré-rempli ;
- désactivé par défaut (`LLM_USAGE_ENABLED=0`).

L'attribution (compte, organisation) passe par une variable de contexte posée
par l'appelant (`attribute`) : chat_flow, analyse de contrats, rédaction.
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from app import config
from app.database import get_db, utcnow

log = logging.getLogger("xeer.llm_usage")

ENGINES = ("xeer", "law", "comparison", "contracts", "drafting")
STATUSES = ("ok", "error", "unavailable")
CURRENCIES = ("USD", "EUR", "DJF")
MAX_DAYS = 366

_actor: contextvars.ContextVar[tuple[int | None, int | None]] = contextvars.ContextVar(
    "llm_usage_actor", default=(None, None))


class PricingError(ValueError):
    pass


@contextlib.contextmanager
def attribute(user_id: int | None, organization_id: int | None) -> Iterator[None]:
    """Attribue les appels LLM du bloc à ce compte et à cette organisation."""
    token = _actor.set((user_id, organization_id))
    try:
        yield
    finally:
        _actor.reset(token)


def record(*, engine: str, provider: str, model: str, prompt_tokens: int | None = None,
           completion_tokens: int | None = None, duration_ms: int | None = None,
           status: str = "ok", fallback_used: bool = False) -> None:
    """Écrit une ligne d'usage. Jamais bloquant, jamais d'exception vers l'appelant."""
    if not config.LLM_USAGE_ENABLED:
        return
    user_id, organization_id = _actor.get()
    try:
        with get_db() as db:
            db.execute(
                "INSERT INTO llm_usage_events (created_at, engine, provider, model, user_id, "
                "organization_id, prompt_tokens, completion_tokens, duration_ms, status, "
                "fallback_used) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (utcnow(), engine, provider[:80], (model or "inconnu")[:120], user_id,
                 organization_id, prompt_tokens, completion_tokens, duration_ms,
                 status if status in STATUSES else "error", 1 if fallback_used else 0))
    except Exception:  # noqa: BLE001 — le suivi ne doit jamais casser une réponse
        log.warning("Usage LLM non enregistré", extra={"engine": engine}, exc_info=True)


@contextlib.contextmanager
def timed(engine: str, provider: str, model: str) -> Iterator[dict]:
    """Mesure un appel ; l'appelant complète `info` (jetons, fournisseur réel…)."""
    from app.llm.provider import LLMUnavailableError

    info: dict = {"provider": provider, "model": model}
    started = time.monotonic()
    status = "ok"
    try:
        yield info
    except LLMUnavailableError:
        status = "unavailable"
        raise
    except Exception:
        status = "error"
        raise
    finally:
        record(engine=engine, provider=info["provider"], model=info["model"],
               prompt_tokens=info.get("prompt_tokens"),
               completion_tokens=info.get("completion_tokens"),
               duration_ms=int((time.monotonic() - started) * 1000), status=status,
               fallback_used=bool(info.get("fallback_used")))


# --------------------------------------------------------------------------
# Tarifs (saisis, jamais pré-remplis)
# --------------------------------------------------------------------------
def _num(value, field: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PricingError(f"{field} : nombre attendu.") from exc
    if number < 0 or number != number or number > 1e9:
        raise PricingError(f"{field} : valeur hors bornes.")
    return number


def add_pricing(*, provider: str, model: str, currency: str, input_per_million=None,
                output_per_million=None, per_call=None, valid_from: str | None = None,
                note: str | None = None, actor: str) -> dict:
    provider, model = (provider or "").strip(), (model or "").strip()
    if not provider or not model:
        raise PricingError("Fournisseur et modèle obligatoires.")
    currency = (currency or "").strip().upper()
    if currency not in CURRENCIES:
        raise PricingError(f"Devise attendue : {', '.join(CURRENCIES)}.")
    prices = {"input_per_million": _num(input_per_million, "Prix entrée"),
              "output_per_million": _num(output_per_million, "Prix sortie"),
              "per_call": _num(per_call, "Prix par appel")}
    if all(v is None for v in prices.values()):
        raise PricingError("Au moins un prix est requis.")
    day = (valid_from or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError as exc:
        raise PricingError("Date d'effet au format AAAA-MM-JJ.") from exc
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO llm_pricing (provider, model, currency, input_per_million, "
            "output_per_million, per_call, valid_from, note, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (provider[:80], model[:120], currency, prices["input_per_million"],
             prices["output_per_million"], prices["per_call"], day,
             (note or "").strip()[:300] or None, actor, utcnow()))
    return {"id": cur.lastrowid, "provider": provider, "model": model, "currency": currency,
            "valid_from": day, **prices}


def list_pricing() -> list[dict]:
    with get_db() as db:
        rows = db.execute("SELECT id, provider, model, currency, input_per_million, "
                          "output_per_million, per_call, valid_from, note, created_by, "
                          "created_at FROM llm_pricing ORDER BY provider, model, valid_from DESC, "
                          "id DESC").fetchall()
    return [dict(r) for r in rows]


def _base_provider(provider: str) -> str:
    # « vllm+secours:current » : l'appel a été servi par l'un des deux ; la ligne
    # d'usage porte déjà le fournisseur réel (voir MeteredProvider).
    return provider.split("+", 1)[0]


def _price_for(prices: list[dict], provider: str, model: str, day: str) -> dict | None:
    """Tarif en vigueur à `day` (le plus récent dont la date d'effet est ≤ day)."""
    best = None
    for p in prices:
        if p["provider"] == provider and p["model"] == model and p["valid_from"] <= day:
            if best is None or (p["valid_from"], p["id"]) > (best["valid_from"], best["id"]):
                best = p
    return best


def _cost(price: dict | None, calls: int, prompt: int | None, completion: int | None,
          unknown_tokens: int) -> float | None:
    """Coût estimé ; None si le tarif manque ou si des jetons inconnus le rendent faux."""
    if price is None:
        return None
    total = 0.0
    if price["per_call"] is not None:
        total += price["per_call"] * calls
    needs_tokens = (price["input_per_million"] is not None
                    or price["output_per_million"] is not None)
    if needs_tokens:
        if unknown_tokens:
            return None      # tarif au jeton mais jetons inconnus : pas d'estimation
        if price["input_per_million"] is not None:
            total += price["input_per_million"] * (prompt or 0) / 1_000_000
        if price["output_per_million"] is not None:
            total += price["output_per_million"] * (completion or 0) / 1_000_000
    return round(total, 6)


# --------------------------------------------------------------------------
# Lecture
# --------------------------------------------------------------------------
def summary(days: int = 30, organization_id: int | None = None,
            with_costs: bool = True) -> dict:
    days = max(1, min(int(days), MAX_DAYS))
    since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    where, params = ["created_at >= ?"], [since]
    if organization_id is not None:
        where.append("organization_id = ?")
        params.append(organization_id)
    with get_db() as db:
        rows = db.execute(
            "SELECT substr(created_at, 1, 10) AS day, engine, provider, model, "
            "organization_id, status, COUNT(*) AS calls, SUM(prompt_tokens) AS prompt, "
            "SUM(completion_tokens) AS completion, "
            "SUM(CASE WHEN prompt_tokens IS NULL OR completion_tokens IS NULL THEN 1 ELSE 0 END)"
            " AS unknown_tokens, SUM(fallback_used) AS fallbacks "
            "FROM llm_usage_events WHERE " + " AND ".join(where)
            + " GROUP BY substr(created_at, 1, 10), engine, provider, model, organization_id, "
              "status", params).fetchall()
        org_names = {}
        if organization_id is None:
            org_names = {r["id"]: r["name"] for r in db.execute(
                "SELECT id, name FROM organizations").fetchall()}
    prices = list_pricing() if with_costs else []

    def bucket() -> dict:
        return {"calls": 0, "errors": 0, "prompt_tokens": 0, "completion_tokens": 0,
                "calls_without_tokens": 0, "fallbacks": 0, "cost": {}, "cost_unestimated": 0}

    total, by_engine, by_day, by_org, by_model = bucket(), {}, {}, {}, {}
    for raw in rows:
        r = dict(raw)
        calls = int(r["calls"])
        ok_calls = calls if r["status"] == "ok" else 0
        price = (_price_for(prices, _base_provider(r["provider"]), r["model"], r["day"])
                 if with_costs and ok_calls else None)
        cost = (_cost(price, ok_calls, r["prompt"], r["completion"], int(r["unknown_tokens"]))
                if ok_calls else None)
        org_key = r["organization_id"]
        keys = ((total, None), (by_engine, r["engine"]), (by_day, r["day"]),
                (by_org, org_key), (by_model, f"{r['provider']} · {r['model']}"))
        for target, key in keys:
            b = target if key is None and target is total else target.setdefault(key, bucket())
            b["calls"] += calls
            b["errors"] += calls - ok_calls
            b["prompt_tokens"] += int(r["prompt"] or 0)
            b["completion_tokens"] += int(r["completion"] or 0)
            b["calls_without_tokens"] += int(r["unknown_tokens"])
            b["fallbacks"] += int(r["fallbacks"] or 0)
            if with_costs and ok_calls:
                if cost is None:
                    b["cost_unestimated"] += ok_calls
                else:
                    cur = price["currency"]
                    b["cost"][cur] = round(b["cost"].get(cur, 0.0) + cost, 6)

    def clean(b: dict) -> dict:
        if not with_costs:
            b = {k: v for k, v in b.items() if k not in ("cost", "cost_unestimated")}
        return b

    return {
        "enabled": config.LLM_USAGE_ENABLED,
        "since": since, "days": days,
        "total": clean(total),
        "by_engine": [{"engine": k, **clean(v)} for k, v in sorted(by_engine.items())],
        "by_day": [{"day": k, **clean(v)} for k, v in sorted(by_day.items())],
        "by_organization": [{"organization_id": k,
                             "organization": org_names.get(k) if k is not None else None,
                             **clean(v)}
                            for k, v in sorted(by_org.items(), key=lambda kv: -kv[1]["calls"])],
        "by_model": [{"model": k, **clean(v)} for k, v in sorted(by_model.items())],
        "note": ("Coûts ESTIMÉS à partir des tarifs saisis, dans leur devise. « Non estimé » : "
                 "aucun tarif pour ce modèle à cette date, ou tarif au jeton sans jetons connus "
                 "(moteur Xeer, réponses en flux). Ce n'est pas une facture."),
    }
