"""Évaluation du moteur Droit de Djibouti (compatibilité phase 3).

Le code vit désormais dans app/corpus/evaluate.py (présent dans l'image Docker, comme
la CLI d'ingestion). Ce script garde la même interface :

    python scripts/eval_law.py [--file F] [--k 5] [--generate] [--only-validated] [--json R]

Pour les campagnes de domaine (phase 12) : python -m app.corpus.evaluate --campaign fiscal
Voir tests/eval/README.md et docs/CORPUS_DOMAINS.md.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.corpus.evaluate import evaluate, load  # noqa: E402,F401
from app.corpus.evaluate import main as _main  # noqa: E402


def main() -> int:
    argv = sys.argv[1:]
    if "--file" not in argv:
        argv = ["--file", str(ROOT / "tests" / "eval" / "law_eval.jsonl"), *argv]
    return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
