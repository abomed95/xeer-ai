"""Envoi de la file d'emails : `python -m app.notify.send [--limit N] [--dry-run] [--json]`.

À lancer périodiquement (Cloud Run Job + Cloud Scheduler, voir docs/EMAIL.md) : sur
Cloud Run, le CPU d'une instance est réduit dès la réponse envoyée, l'envoi en tâche
de fond après une requête n'est donc qu'un raccourci, pas une garantie.
Code de sortie 1 si la configuration est incomplète ou si un email a échoué
définitivement.
"""
import argparse
import json
import sys

from app.notify import outbox


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--dry-run", action="store_true",
                        help="ne rien envoyer : compter seulement les emails dus")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = outbox.drain(limit=max(1, args.limit), dry_run=args.dry_run)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        if report.get("reason"):
            print(report["reason"])
        print(f"envoyés : {report['sent']} · à réessayer : {report['retry']} · "
              f"échecs définitifs : {report['failed']} · non envoyés (essai) : {report['skipped']}")
    return 1 if report.get("reason") or report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
