"""Évaluation du moteur Droit : jeu général ou jeu d'une campagne de domaine (phase 12).

    python -m app.corpus.evaluate --campaign fiscal                    # mesure, sans écrire
    python -m app.corpus.evaluate --campaign fiscal --only-validated --record --actor EMAIL
    python -m app.corpus.evaluate --all --only-validated --record --actor EMAIL
    python -m app.corpus.evaluate --file tests/eval/law_eval.jsonl     # jeu général (phase 3)
    python -m app.corpus.evaluate --campaign fiscal --suggest          # aide à la validation

--suggest n'évalue rien et n'écrit rien : pour chaque question, il affiche les articles
que le moteur trouve AUJOURD'HUI dans le corpus publié (y compris sous le seuil de
pertinence, signalés), avec un extrait, pour aider la personne qui valide le jeu à
renseigner expected_articles. Le choix reste humain : rien n'est recopié dans le jeu.

Exige PostgreSQL (DATABASE_URL) avec le corpus publié et les embeddings configurés
(LAW_EMBEDDING_*). Avec --generate, le fournisseur LLM du moteur Droit est appelé
(coût). --record enregistre la mesure (legal_domain_eval_runs) : seule une mesure
« --only-validated » peut rendre une campagne « prête ».

Métriques (voir tests/eval/README.md) : rappel@k, refus corrects, faux refus,
citations valides (--generate) et, nouveau, précision de domaine : part des passages
retenus qui viennent d'un texte du domaine de la campagne (ou d'un texte sans domaine,
toujours inclus dans les filtres d'espace). Les questions de refus dont le domaine est
désormais couvert par des textes publiés sont écartées et listées (« refus caducs »).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app import workspaces
from app.corpus import campaigns


def _ratio(a, b):
    return None if b == 0 else round(a / b, 3)


def evaluate(items: list[dict], k: int, generate: bool, engine=None, *,
             campaign: campaigns.Campaign | None = None,
             covered_domains: set[str] | None = None) -> dict:
    from app.engines.base import UserContext
    from app.engines.law_engine import LawEngine, detect_language

    engine = engine or LawEngine()
    obsolete = set(campaigns.obsolete_refusals(items, covered_domains or set()))
    wanted = {workspaces.fold(d) for d in campaign.domains} if campaign else None
    rows, recalls = [], []
    refusals_ok = refusals_total = false_refusals = answerable = 0
    first_pass_ok = final_ok = generated = 0
    in_domain = retrieved_total = 0
    for item in items:
        row = {"id": item["id"], "status": item["status"]}
        if item["id"] in obsolete:
            row["skipped"] = "refus caduc : le domaine est désormais couvert"
            rows.append(row)
            continue
        if item.get("expect_somali_redirect"):
            row["somali_redirect"] = detect_language(item["question"]) == "so"
            rows.append(row)
            continue
        passages = engine.retrieve(item["question"], k=k)
        found = [(p.metadata["document_id"], p.metadata["article_number"]) for p in passages]
        row["retrieved"] = [f"{d}:{a}" for d, a in found]
        if item.get("expect_refusal"):
            refusals_total += 1
            row["refused"] = not passages
            refusals_ok += int(not passages)
        else:
            answerable += 1
            false_refusals += int(not passages)
            expected = item.get("expected_articles")
            if expected:
                hits = sum((e["document_id"], e["article_number"]) in found for e in expected)
                row["recall"] = hits / len(expected)
                recalls.append(row["recall"])
            if wanted is not None:
                for p in passages:
                    domain = (p.metadata.get("domain") or "").strip()
                    retrieved_total += 1
                    in_domain += int(not domain or workspaces.fold(domain) in wanted)
        if generate and passages:
            result = engine.answer(item["question"], [], UserContext(top_k=k))
            generated += 1
            row["warnings"] = result.warnings
            first_pass_ok += int("regenerated" not in result.warnings)
            final_ok += int("prudent_answer" not in result.warnings)
        rows.append(row)

    return {
        "questions": len(items),
        "not_validated": sum(i["status"] != "valide" for i in items),
        f"recall_at_{k}": _ratio(sum(recalls), len(recalls)),
        "recall_measured_on": len(recalls),
        "correct_refusal_rate": _ratio(refusals_ok, refusals_total),
        "false_refusal_rate": _ratio(false_refusals, answerable),
        "domain_precision": _ratio(in_domain, retrieved_total) if wanted is not None else None,
        "obsolete_refusals": sorted(obsolete),
        "citation_first_pass_rate": _ratio(first_pass_ok, generated) if generate else None,
        "non_prudent_answer_rate": _ratio(final_ok, generated) if generate else None,
        "details": rows,
    }


EXCERPT_CHARS = 220


def suggest(items: list[dict], k: int, engine=None, *,
            campaign: campaigns.Campaign | None = None, domain_filter: bool = True) -> list[dict]:
    """Articles candidats par question, pour aider la validation humaine d'un jeu.

    Lecture seule. Les passages sous le seuil de pertinence sont inclus et marqués
    (below_threshold) : si le bon article n'apparaît que là, la question révèle un
    défaut de recherche à corriger, pas un article à ignorer. Avec une campagne et
    domain_filter, la recherche est limitée à ses domaines (plus les textes sans
    domaine, comme les filtres d'espace).
    """
    from app.engines.law_engine import LawEngine, detect_language
    from app.rag import hybrid_search

    engine = engine or LawEngine()
    filters = None
    if campaign and domain_filter:
        filters = {"domains": tuple(workspaces.fold(d) for d in campaign.domains)}
    out = []
    for item in items:
        entry = {"id": item["id"], "status": item.get("status"), "question": item["question"],
                 "expect_refusal": bool(item.get("expect_refusal")),
                 "current_expected": item.get("expected_articles"), "candidates": []}
        if item.get("expect_somali_redirect") or detect_language(item["question"]) == "so":
            entry["note"] = "question en somali : réorientation, aucune recherche"
            out.append(entry)
            continue
        seen = set()
        for hit in engine._hits(item["question"], filters, k):
            p = engine._to_passage(hit)
            key = (p.metadata["document_id"], p.metadata["article_number"])
            if key in seen:
                continue
            seen.add(key)
            text = " ".join(p.text.split())
            entry["candidates"].append({
                "document_id": key[0], "article_number": key[1],
                "article_label": p.metadata.get("article_label"),
                "document_title": p.metadata.get("document_title"),
                "domain": p.metadata.get("domain"),
                "legal_status": p.metadata.get("legal_status"),
                "score": None if p.score is None else round(float(p.score), 3),
                "below_threshold": not hybrid_search.is_relevant(hit),
                "excerpt": text[:EXCERPT_CHARS] + ("…" if len(text) > EXCERPT_CHARS else ""),
            })
        out.append(entry)
    return out


def format_suggestions(entries: list[dict]) -> str:
    lines = ["Suggestions d'articles : à CONFIRMER en lisant le texte. Rien n'est écrit dans le "
             "jeu d'évaluation.", ""]
    for e in entries:
        tag = "refus attendu" if e["expect_refusal"] else e["status"]
        lines.append(f"[{e['id']}] ({tag}) {e['question']}")
        if e.get("note"):
            lines.append(f"    {e['note']}")
        elif not e["candidates"]:
            lines.append("    aucun passage trouvé")
        for c in e["candidates"]:
            flag = "  [sous le seuil]" if c["below_threshold"] else ""
            label = c["article_label"] or "sans libellé"
            domain = c["domain"] or "sans domaine"
            lines.append(f"    - {c['document_id']} art. {c['article_number'] or '?'} ({label})"
                         f" · {domain} · {c['legal_status']} · score {c['score']}{flag}")
            lines.append(f"      « {c['excerpt']} »")
            if c["article_number"] and not e["expect_refusal"]:
                lines.append("      " + json.dumps({"document_id": c["document_id"],
                                                    "article_number": c["article_number"]},
                                                   ensure_ascii=False))
        if e["expect_refusal"] and any(not c["below_threshold"] for c in e["candidates"]):
            lines.append("    ATTENTION : refus attendu mais des passages passent le seuil.")
        lines.append("")
    return "\n".join(lines)


def load(path: Path, only_validated: bool) -> list[dict]:
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    return [i for i in items if i["status"] == "valide"] if only_validated else items


def run_campaign(code: str, *, k: int, generate: bool, only_validated: bool,
                 record: bool, actor: str | None, engine=None) -> dict:
    from app.corpus import service

    c = campaigns.get(code)
    items, sha = campaigns.load_eval(code)
    if only_validated:
        items = [i for i in items if i["status"] == "valide"]
    report = evaluate(items, k, generate, engine, campaign=c,
                      covered_domains=service.covered_domains())
    if record:
        if not actor:
            raise campaigns.CampaignError("--record exige --actor (qui a lancé la mesure).")
        report["recorded"] = service.record_run(code, report, k=k, only_validated=only_validated,
                                                generated=generate, eval_sha256=sha, actor=actor)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--campaign", choices=sorted(campaigns.BY_CODE))
    target.add_argument("--all", action="store_true", help="toutes les campagnes")
    target.add_argument("--file", type=Path, help="jeu d'évaluation libre (sans enregistrement)")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--only-validated", action="store_true")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--actor", help="adresse de la personne qui lance la mesure")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--suggest", action="store_true",
                        help="aide à la validation : articles candidats (lecture seule)")
    parser.add_argument("--ids", help="avec --suggest : identifiants, séparés par des virgules")
    parser.add_argument("--no-domain-filter", action="store_true",
                        help="avec --suggest : chercher dans tout le corpus publié")
    args = parser.parse_args(argv)

    if args.suggest:
        if args.record or args.generate or args.all:
            parser.error("--suggest s'utilise seul, avec --campaign ou --file.")
        if args.campaign:
            camp = campaigns.get(args.campaign)
            items, _ = campaigns.load_eval(args.campaign)
        else:
            camp = None
            items = load(args.file or Path("tests/eval/law_eval.jsonl"), args.only_validated)
        if args.ids:
            wanted_ids = {i.strip() for i in args.ids.split(",") if i.strip()}
            unknown = wanted_ids - {i["id"] for i in items}
            if unknown:
                parser.error(f"identifiant(s) inconnu(s) : {', '.join(sorted(unknown))}")
            items = [i for i in items if i["id"] in wanted_ids]
        entries = suggest(items, args.k, campaign=camp,
                          domain_filter=not args.no_domain_filter)
        print(format_suggestions(entries))
        if args.json:
            args.json.write_text(json.dumps(entries, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        return 0

    if args.campaign or args.all:
        codes = [args.campaign] if args.campaign else [c.code for c in campaigns.CAMPAIGNS]
        reports = {}
        for code in codes:
            reports[code] = run_campaign(code, k=args.k, generate=args.generate,
                                         only_validated=args.only_validated,
                                         record=args.record, actor=args.actor)
    else:
        if args.record:
            parser.error("--record s'utilise avec --campaign ou --all.")
        from app.corpus import service

        path = args.file or Path("tests/eval/law_eval.jsonl")
        reports = {path.name: evaluate(load(path, args.only_validated), args.k, args.generate,
                                       covered_domains=service.covered_domains())}

    for name, report in reports.items():
        if report["not_validated"]:
            print(f"ATTENTION [{name}] : {report['not_validated']} question(s) non validée(s) "
                  "par un juriste : résultats indicatifs.", file=sys.stderr)
        if report["obsolete_refusals"]:
            print(f"ATTENTION [{name}] : refus caducs écartés (domaine désormais couvert) : "
                  f"{', '.join(report['obsolete_refusals'])}. À réécrire par un juriste.",
                  file=sys.stderr)
    summary = {n: {k: v for k, v in r.items() if k != "details"} for n, r in reports.items()}
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    if args.json:
        args.json.write_text(json.dumps(reports, ensure_ascii=False, indent=2, default=str),
                             encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
