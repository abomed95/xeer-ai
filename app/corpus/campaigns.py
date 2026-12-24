"""Campagnes d'élargissement du corpus (phase 12) : une par domaine, avec son jeu d'évaluation.

Backlog : « Élargissement du corpus domaine par domaine (commercial et sociétés, fiscal,
douanier, bancaire avec les textes de la Banque Centrale, pénal, procédure civile, marchés
publics…), chacun avec son jeu d'évaluation. »

Ce module ne contient AUCUN texte de loi ni aucune liste de textes « attendus » : les textes
à réunir sont saisis par les éditeurs juridiques (plan de corpus, table legal_corpus_targets)
et les documents sont déposés dans la bibliothèque, comme avant. Il décrit seulement :
  - les campagnes et les domaines du vocabulaire fermé qu'elles couvrent ;
  - leur jeu d'évaluation (app/corpus/evals/<campagne>.jsonl, même format que
    tests/eval/law_eval.jsonl) ;
  - les critères, configurables, qui disent si un domaine est prêt (calcul pur, sans base).

L'état « prête » est INFORMATIF : il ne masque ni ne bloque aucun texte publié.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from app import config, workspaces

EVALS_DIR = Path(__file__).resolve().parent / "evals"


@dataclass(frozen=True)
class Campaign:
    code: str
    label: str
    domains: tuple[str, ...]
    scope: str          # ce que couvre la campagne, sans citer de texte précis
    order: int


CAMPAIGNS: tuple[Campaign, ...] = (
    Campaign("commercial", "Commercial et sociétés", ("commercial", "sociétés"),
             "Commerçants, actes de commerce, registre du commerce, sociétés commerciales.", 1),
    Campaign("fiscal", "Fiscal", ("fiscal",),
             "Impôts directs et indirects, procédures et sanctions fiscales.", 2),
    Campaign("douanier", "Douanier", ("douanier",),
             "Droits de douane, dédouanement, régimes suspensifs, contentieux douanier.", 3),
    Campaign("bancaire", "Bancaire et monétaire", ("bancaire", "monétaire", "financier"),
             "Établissements de crédit, microfinance, paiements, y compris les textes "
             "de la Banque Centrale de Djibouti.", 4),
    Campaign("penal", "Pénal", ("pénal",),
             "Infractions et peines, responsabilité pénale.", 5),
    Campaign("procedure_civile", "Procédure civile", ("procédure",),
             "Saisine des juridictions civiles, voies de recours, voies d'exécution.", 6),
    Campaign("marches_publics", "Marchés publics", ("marchés publics",),
             "Passation, exécution et contentieux des marchés publics.", 7),
)
BY_CODE = {c.code: c for c in CAMPAIGNS}
TARGET_STATUSES = ("wanted", "obtained", "not_available")


class CampaignError(ValueError):
    pass


def get(code: str) -> Campaign:
    try:
        return BY_CODE[code]
    except KeyError:
        raise CampaignError(f"Campagne inconnue : « {code} ».") from None


def for_domain(domain: str | None) -> Campaign | None:
    """Campagne qui couvre ce domaine (None si aucune, ou domaine vide)."""
    if not domain:
        return None
    folded = workspaces.fold(domain)
    for c in CAMPAIGNS:
        if any(workspaces.fold(d) == folded for d in c.domains):
            return c
    return None


# --------------------------------------------------------------------------
# Jeux d'évaluation
# --------------------------------------------------------------------------
def eval_path(code: str) -> Path:
    get(code)
    return EVALS_DIR / f"{code}.jsonl"


def load_eval(code: str) -> tuple[list[dict], str]:
    """(questions, empreinte SHA-256 du fichier). L'empreinte date l'évaluation."""
    raw = eval_path(code).read_bytes()
    items = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    return items, hashlib.sha256(raw).hexdigest()


def eval_stats(items: list[dict]) -> dict:
    validated = [i for i in items if i.get("status") == "valide"]
    return {
        "questions": len(items),
        "validated": len(validated),
        "validated_refusals": sum(bool(i.get("expect_refusal")) for i in validated),
        "validated_with_articles": sum(bool(i.get("expected_articles")) for i in validated),
    }


# --------------------------------------------------------------------------
# Critères de préparation (calcul pur)
# --------------------------------------------------------------------------
def thresholds() -> dict:
    return {
        "min_validated": config.LAW_CAMPAIGN_MIN_VALIDATED,
        "min_refusals": config.LAW_CAMPAIGN_MIN_REFUSALS,
        "min_recall": config.LAW_CAMPAIGN_MIN_RECALL,
        "min_correct_refusal": config.LAW_CAMPAIGN_MIN_CORRECT_REFUSAL,
        "max_false_refusal": config.LAW_CAMPAIGN_MAX_FALSE_REFUSAL,
        "min_domain_precision": config.LAW_CAMPAIGN_MIN_DOMAIN_PRECISION,
    }


def readiness(*, coverage: dict, stats: dict, eval_sha256: str, last_run: dict | None) -> dict:
    """État d'une campagne et liste de ce qui manque, en clair.

    coverage : {"published_documents", "corpus_fingerprint", ...} (service.coverage)
    last_run : dernière évaluation enregistrée (service.last_run) ou None.
    États : a_constituer (aucun texte publié), jeu_a_valider (jeu d'évaluation
    insuffisamment validé), a_evaluer (pas d'évaluation à jour), a_ameliorer
    (évaluation sous les seuils), prete.
    """
    t = thresholds()
    missing: list[str] = []
    if not coverage.get("published_documents"):
        missing.append("Aucun texte publié dans les domaines de la campagne.")
        state = "a_constituer"
    else:
        state = None
    if stats["validated"] < t["min_validated"]:
        missing.append(f"Jeu d'évaluation : {stats['validated']} question(s) validée(s) par un "
                       f"juriste sur {t['min_validated']} requises.")
    if stats["validated_refusals"] < t["min_refusals"]:
        missing.append(f"Jeu d'évaluation : {stats['validated_refusals']} question(s) de refus "
                       f"validée(s) sur {t['min_refusals']} requises.")
    if state is None and missing:
        state = "jeu_a_valider"

    failures: list[str] = []
    if state is None:
        if last_run is None:
            missing.append("Aucune évaluation enregistrée.")
            state = "a_evaluer"
        elif not last_run.get("only_validated"):
            missing.append("La dernière évaluation incluait des questions non validées.")
            state = "a_evaluer"
        elif last_run.get("eval_sha256") != eval_sha256:
            missing.append("Le jeu d'évaluation a changé depuis la dernière évaluation.")
            state = "a_evaluer"
        elif ((last_run.get("corpus") or {}).get("fingerprint")
              != coverage.get("corpus_fingerprint")):
            missing.append("Le corpus du domaine a changé depuis la dernière évaluation.")
            state = "a_evaluer"
        else:
            m = last_run.get("metrics") or {}
            k = last_run.get("k")
            checks = (
                (m.get(f"recall_at_{k}"), ">=", t["min_recall"], f"rappel@{k}"),
                (m.get("correct_refusal_rate"), ">=", t["min_correct_refusal"], "refus corrects"),
                (m.get("false_refusal_rate"), "<=", t["max_false_refusal"], "faux refus"),
                (m.get("domain_precision"), ">=", t["min_domain_precision"],
                 "précision de domaine"),
            )
            for value, op, limit, name in checks:
                if value is None:
                    failures.append(f"{name} : non mesuré.")
                elif (op == ">=" and value < limit) or (op == "<=" and value > limit):
                    failures.append(f"{name} : {value:.0%} (seuil {op} {limit:.0%}).")
            missing += failures
            state = "a_ameliorer" if failures else "prete"
    return {"state": state, "missing": missing, "thresholds": t}


def obsolete_refusals(items: list[dict], covered_domains: set[str]) -> list[str]:
    """Questions de refus d'un jeu dont le domaine est désormais couvert par le corpus.

    Ex. : « vol avec violence » était hors corpus pilote (refus attendu) ; une fois des
    textes pénaux publiés, ce refus n'est plus la bonne réponse. Ces questions sont
    écartées du calcul et signalées, jamais réécrites automatiquement.
    """
    covered = {workspaces.fold(d) for d in covered_domains}
    return [i["id"] for i in items if i.get("expect_refusal") and i.get("domain")
            and workspaces.fold(i["domain"]) in covered]
