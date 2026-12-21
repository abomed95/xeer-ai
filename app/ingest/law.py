"""CLI d'ingestion du corpus djibouti_law (moteur Droit de Djibouti).

Aucun téléchargement ni scraping : un administrateur fournit un PDF obtenu
légalement. Pipeline :

  contrôle type/taille → SHA-256 + doublon → extraction PyMuPDF → OCR Tesseract
  (fra) des pages sans couche texte → détection de langue → découpage
  Livre/Titre/Chapitre/Section/Article → 1 article = 1 unité (alinéas au-delà
  de LAW_MAX_ARTICLE_TOKENS) → embeddings → statut pending_review.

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
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import date
from pathlib import Path

from app import config, database
from app.ingest import law_parser, pdf
from app.rag import law_store
from app.rag.embeddings import get_embedder, to_pgvector

DOCUMENT_TYPES = ("constitution", "code", "loi", "ordonnance", "decret", "arrete", "traite")
DOCUMENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,99}$")


class IngestError(Exception):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_file(path: Path, max_mb: int) -> int:
    if not path.is_file():
        raise IngestError(f"Fichier introuvable : {path}")
    if path.suffix.lower() != ".pdf":
        raise IngestError("Seuls les fichiers PDF sont acceptés.")
    size = path.stat().st_size
    if size == 0:
        raise IngestError("Fichier vide.")
    if size > max_mb * 1024 * 1024:
        raise IngestError(f"Fichier trop volumineux ({size / 1e6:.1f} Mo > {max_mb} Mo).")
    with path.open("rb") as fh:
        if not fh.read(1024).lstrip().startswith(b"%PDF-"):
            raise IngestError("Le contenu n'est pas un PDF (signature %PDF- absente).")
    return size


def _iso_date(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise IngestError(f"Date invalide « {value} » (format AAAA-MM-JJ).") from exc


def check_meta(meta: law_store.DocumentMeta) -> None:
    if not DOCUMENT_ID_RE.match(meta.document_id):
        raise IngestError("document_id : minuscules, chiffres, . _ - (2 à 100 caractères).")
    if meta.document_type not in DOCUMENT_TYPES:
        raise IngestError(f"document_type inconnu (attendu : {', '.join(DOCUMENT_TYPES)}).")
    blob = f"{meta.title} {meta.official_reference or ''} {meta.document_id}".lower()
    if "ohada" in blob:
        # CLAUDE.md : Djibouti n'est pas membre de l'OHADA.
        raise IngestError("Djibouti n'est pas membre de l'OHADA : les Actes uniformes OHADA "
                          "sont exclus du corpus djibouti_law.")


def prepare_units(parsed: law_parser.ParseResult, title: str) -> list[dict]:
    units = []
    for a in parsed.articles:
        units.append({
            "position": a.position, "article_number": a.article_number,
            "article_label": a.article_label, "chunk_index": a.chunk_index,
            "chunk_count": a.chunk_count, "book": a.book, "title_heading": a.title_heading,
            "chapter": a.chapter, "section": a.section, "breadcrumb": a.breadcrumb(title),
            "text": a.text, "indexed_text": a.indexed_text(title), "page_number": a.page_number,
            "page_end": a.page_end, "amendment_references": a.amendment_references,
            "checksum": hashlib.sha256(a.text.encode("utf-8")).hexdigest(),
        })
    return units


def store_original(path: Path, document_id: str, checksum: str) -> str:
    """Copie le PDF original, nommé par son empreinte (jamais écrasé)."""
    target_dir = Path(config.LAW_STORAGE_DIR) / document_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{checksum}.pdf"
    if not target.exists():
        shutil.copy2(path, target)
        os.chmod(target, 0o440)
    return str(target)


def ingest(path: Path, meta: law_store.DocumentMeta, *, actor: str, version_label: str | None,
           dry_run: bool, allow_ocr: bool = True, embedder=None) -> dict:
    check_meta(meta)
    size = check_file(path, config.LAW_MAX_FILE_MB)
    checksum = sha256_file(path)
    if not dry_run:
        law_store.require_postgres()
        law_store.require_admin(actor)
        existing = law_store.find_version_by_checksum(checksum)
        if existing:
            raise IngestError(
                f"Doublon : ce fichier (SHA-256 {checksum[:12]}…) est déjà la version "
                f"{existing['id']} du document « {existing['document_id']} » "
                f"(statut {existing['validation_status']}).")

    pages, extraction = pdf.extract_pages(str(path), ocr_lang=config.LAW_OCR_LANG,
                                          allow_ocr=allow_ocr)
    language = pdf.detect_language("\n".join(t for _, t in pages))
    parsed = law_parser.parse(pages, max_tokens=config.LAW_MAX_ARTICLE_TOKENS)
    report = {**parsed.report, **extraction, "detected_language": language,
              "file_size": size, "checksum": checksum}
    warnings = []
    if language != meta.language:
        warnings.append(f"Langue détectée « {language} », déclarée « {meta.language} ».")
    if report["missing_numbers"] or report["duplicate_numbers"]:
        warnings.append("Numéros d'articles manquants ou en double : vérifier l'OCR et le découpage.")
    if extraction["pages_without_text_layer"] and not extraction["ocr_pages"]:
        warnings.append("Pages sans couche texte et OCR indisponible (pytesseract + tesseract-ocr-fra).")
    if report["articles_detected"] == 0:
        warnings.append("Aucun article détecté.")
    report["warnings"] = warnings

    if dry_run:
        return {"dry_run": True, "report": report,
                "sample": [u["breadcrumb"] for u in prepare_units(parsed, meta.title)[:10]]}
    if report["articles_detected"] == 0:
        raise IngestError("Aucun article détecté : rien n'est enregistré. Voir le rapport (--dry-run).")

    units = prepare_units(parsed, meta.title)
    embedder = embedder or get_embedder()
    vectors = embedder.embed_documents([u["indexed_text"] for u in units])
    for unit, vector in zip(units, vectors):
        unit["embedding"] = to_pgvector(vector)

    stored = store_original(path, meta.document_id, checksum)
    result = law_store.store_ingestion(
        meta=meta, version_label=version_label, source_file=stored,
        original_filename=path.name, checksum=checksum, file_size=size,
        page_count=extraction["page_count"], language=language, report=report,
        articles=units, embedding_model=embedder.model, actor=actor)
    return {**result, "report": report}


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingest.law", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="importer un PDF (statut pending_review)")
    p.add_argument("file", type=Path)
    p.add_argument("--document-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--document-type", required=True, choices=DOCUMENT_TYPES)
    for opt in ("domain", "category", "official-reference", "issuing-authority", "source-url",
                "version-label", "publication-date", "effective-from", "effective-to"):
        p.add_argument(f"--{opt}")
    p.add_argument("--language", default="fr")
    p.add_argument("--actor", required=True, help="e-mail d'un compte administrateur")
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
            law_store.require_admin(args.actor)
            n = law_store.set_legal_status(args.version_id, args.legal_status, args.actor,
                                           args.reason, args.articles)
            _print({"updated_units": n})
        else:
            law_store.require_admin(args.actor)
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
