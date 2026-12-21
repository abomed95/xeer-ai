"""CLI d'ingestion du corpus djibouti_law (moteur Droit de Djibouti).

Aucun téléchargement ni scraping : un administrateur fournit un document
obtenu légalement (PDF natif ou scanné, DOCX, TXT, HTML). Même pipeline que
la Bibliothèque juridique de l'interface (app/ingest/pipeline.py) :

  contrôle type/taille → SHA-256 + doublon → conservation de l'original →
  extraction (pypdfium2, OCR Tesseract fra des pages sans couche texte) →
  détection de langue → découpage Livre/Titre/Chapitre/Section/Article →
  filtre anti-injection (signalement) → embeddings → statut pending_review.

Exemples (DATABASE_URL vers la base visée, compte administrateur existant) :

  python -m app.ingest.law ingest constitution.pdf --document-id constitution \\
      --title "Constitution de la République de Djibouti" --document-type constitution \\
      --actor admin@exemple.dj --dry-run
  python -m app.ingest.law list
  python -m app.ingest.law report 3
  python -m app.ingest.law validate 3 --actor admin@exemple.dj
  python -m app.ingest.law publish 3 --actor admin@exemple.dj
  python -m app.ingest.law reject 3 --actor admin@exemple.dj --reason "OCR illisible p. 12"
  python -m app.ingest.law set-status 3 --legal-status amended --articles 12 14 \\
      --reason "Loi n° … (référence à reporter du JO)" --actor admin@exemple.dj

Les dates et statuts inconnus restent vides / to_verify : ne jamais les deviner.
"""
import argparse
import json
import sys
from pathlib import Path

from app import config, database
from app.ingest.pipeline import (  # noqa: F401 — réexportés (compatibilité phase 3)
    DOCUMENT_ID_RE, DOCUMENT_TYPES, IngestError, check_content, check_meta, prepare_units,
    process, sha256_bytes,
)
from app.ingest.pipeline import iso_date as _iso_date
from app.ingest import formats
from app.rag import law_store, storage


def check_file(path: Path, max_mb: int) -> int:
    """Contrôles avant lecture complète : existence, taille, format (extension + signature)."""
    if not path.is_file():
        raise IngestError(f"Fichier introuvable : {path}")
    size = path.stat().st_size
    if size > max_mb * 1024 * 1024:
        raise IngestError(f"Fichier trop volumineux ({size / 1e6:.1f} Mo > {max_mb} Mo).")
    check_content(path.name, path.read_bytes(), max_mb)
    return size


def ingest(path: Path, meta: law_store.DocumentMeta, *, actor: str, version_label: str | None,
           dry_run: bool, allow_ocr: bool = True, embedder=None, detector="default") -> dict:
    check_meta(meta)
    check_file(path, config.LAW_MAX_FILE_MB)
    data = path.read_bytes()
    checksum = sha256_bytes(data)
    key = None
    if not dry_run:
        law_store.require_postgres()
        law_store.require_library_role(actor)
        existing = law_store.find_version_by_checksum(checksum)
        if existing:
            raise IngestError(
                f"Doublon : ce fichier (SHA-256 {checksum[:12]}…) est déjà la version "
                f"{existing['id']} du document « {existing['document_id']} » "
                f"(statut {existing['validation_status']}).")
        ext = formats.detect_format(path.name, data)
        key = storage.get_storage().put(
            storage.storage_key(meta.document_id, checksum, ext), data, checksum=checksum,
            content_type=formats.FORMATS[ext], actor=actor)
    return process(filename=path.name, data=data, meta=meta, actor=actor,
                   version_label=version_label, storage_key=key, dry_run=dry_run,
                   allow_ocr=allow_ocr, embedder=embedder, detector=detector)


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingest.law", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="importer un PDF, DOCX, TXT ou HTML (pending_review)")
    p.add_argument("file", type=Path)
    p.add_argument("--document-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--document-type", required=True, choices=DOCUMENT_TYPES)
    for opt in ("domain", "category", "official-reference", "issuing-authority", "source-url",
                "version-label", "publication-date", "effective-from", "effective-to"):
        p.add_argument(f"--{opt}")
    p.add_argument("--language", default="fr")
    p.add_argument("--actor", required=True, help="e-mail d'un compte admin / super_admin / legal_editor")
    p.add_argument("--dry-run", action="store_true", help="rapport seul, rien n'est enregistré")
    p.add_argument("--no-ocr", action="store_true")

    sub.add_parser("list", help="documents et versions")
    p = sub.add_parser("report", help="rapport et historique d'une version")
    p.add_argument("version_id", type=int)
    for action in ("validate", "publish", "reject", "archive"):
        p = sub.add_parser(action, help=f"{action} une version")
        p.add_argument("version_id", type=int)
        p.add_argument("--actor", required=True)
        p.add_argument("--reason", required=(action == "reject"))
    p = sub.add_parser("set-status", help="statut juridique documenté")
    p.add_argument("version_id", type=int)
    p.add_argument("--legal-status", required=True, choices=law_store.LEGAL_STATUSES)
    p.add_argument("--reason", required=True)
    p.add_argument("--articles", nargs="*")
    p.add_argument("--actor", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "ingest":
            meta = law_store.DocumentMeta(
                document_id=args.document_id, title=args.title, document_type=args.document_type,
                domain=args.domain, category=args.category,
                official_reference=args.official_reference,
                issuing_authority=args.issuing_authority,
                publication_date=_iso_date(args.publication_date),
                effective_from=_iso_date(args.effective_from),
                effective_to=_iso_date(args.effective_to),
                language=args.language, source_url=args.source_url)
            _print(ingest(args.file, meta, actor=args.actor, version_label=args.version_label,
                          dry_run=args.dry_run, allow_ocr=not args.no_ocr))
        elif args.command == "list":
            _print(law_store.list_versions())
        elif args.command == "report":
            _print(law_store.version_summary(args.version_id))
        elif args.command == "set-status":
            law_store.require_library_role(args.actor)
            n = law_store.set_legal_status(args.version_id, args.legal_status, args.actor,
                                           args.reason, args.articles)
            _print({"updated_units": n})
        else:
            law_store.require_library_role(args.actor)
            _print(law_store.transition(args.version_id, args.command, args.actor, args.reason))
    except (IngestError, law_store.LawStoreError, ValueError) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 1
    finally:
        # Sans fermeture explicite, les fils du pool psycopg retardent la sortie.
        database.close_pool()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
