"""Évaluation du moteur Droit de Djibouti sur tests/eval/law_eval.jsonl.

Voir tests/eval/README.md. Exige une base PostgreSQL (DATABASE_URL) contenant
le corpus publié et les embeddings configurés (LAW_EMBEDDING_*). Avec
--generate, le fournisseur LLM du moteur Droit (LLM_PROVIDER_LAW) est appelé.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.engines.base import UserContext  # noqa: E402
from app.engines.law_engine import LawEngine, detect_language  # noqa: E402


def load(path: Path, only_validated: bool) -> list[dict]:
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    return [i for i in items if i["status"] == "valide"] if only_validated else items


def evaluate(items: list[dict], k: int, generate: bool, engine: LawEngine | None = None) -> dict:
    engine = engine or LawEngine()
    rows, recalls = [], []
    refusals_ok = refusals_total = false_refusals = answerable = 0
    first_pass_ok = final_ok = generated = 0
    for item in items:
        row = {"id": item["id"], "status": item["status"]}
        if item.get("expect_somali_redirect"):
            row["somali_redirect"] = detect_language(item["question"]) == "so"
            rows.append(row)
            continue
        passages = engine.retrieve(item["question"], k=k)
        found = [(p.metadata["document_id"], p.metadata["article_number"]) for p in passages]
        row["retrieved"] = [f"{d}:{a}" for d, a in found]
        if item["expect_refusal"]:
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
        if generate and passages:
            result = engine.answer(item["question"], [], UserContext(top_k=k))
            generated += 1
            row["warnings"] = result.warnings
            first_pass_ok += int("regenerated" not in result.warnings)
            final_ok += int("prudent_answer" not in result.warnings)
        rows.append(row)

    def ratio(a, b):
        return None if b == 0 else round(a / b, 3)

    return {
        "questions": len(items),
        "not_validated": sum(i["status"] != "valide" for i in items),
        f"recall_at_{k}": ratio(sum(recalls), len(recalls)),
        "recall_measured_on": len(recalls),
        "correct_refusal_rate": ratio(refusals_ok, refusals_total),
        "false_refusal_rate": ratio(false_refusals, answerable),
        "citation_first_pass_rate": ratio(first_pass_ok, generated) if generate else None,
        "non_prudent_answer_rate": ratio(final_ok, generated) if generate else None,
        "details": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=ROOT / "tests" / "eval" / "law_eval.jsonl")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--only-validated", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = evaluate(load(args.file, args.only_validated), args.k, args.generate)
    if report["not_validated"]:
        print(f"ATTENTION : {report['not_validated']} question(s) non validée(s) par un juriste : "
              "résultats indicatifs.", file=sys.stderr)
    summary = {k: v for k, v in report.items() if k != "details"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
