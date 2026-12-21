"""Enregistre les identifiants de référence du test de non-régression Xeer.

    python scripts/record_xeer_regression.py            # écrit expected_ids
    python scripts/record_xeer_regression.py --check    # compare sans écrire

Appelle directement `app.services.rag.search_xeer` (le pipeline historique,
sans passer par les moteurs) avec les mêmes paramètres que la réponse réelle.
Prérequis : dépendances de requirements.txt et index construit
(`python scripts/build_vector_store.py`) dans XEER_CHROMA_DIR.

Ne régénérer la référence que lorsqu'un changement du corpus ou de l'index est
VOULU : sinon, un écart est précisément la régression que le test doit voir.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tests" / "fixtures" / "xeer_regression.json"


def main() -> int:
    from app.services import rag

    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    k = data["k"]
    n_results = max(min(k, 10), 8)  # même règle que rag.answer_question
    check = "--check" in sys.argv
    differences = 0
    for case in data["cases"]:
        ids = [r["id"] for r in rag.search_xeer(case["question"], n_results=n_results)]
        if check:
            if ids != case.get("expected_ids"):
                differences += 1
                print(f"ÉCART {case['id']}: attendu {case.get('expected_ids')}, obtenu {ids}")
        else:
            case["expected_ids"] = ids
    if check:
        print(f"{len(data['cases']) - differences}/{len(data['cases'])} identiques")
        return 1 if differences else 0
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    data["recorded_from"] = commit or None
    FIXTURE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(data['cases'])} cas enregistrés dans {FIXTURE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
