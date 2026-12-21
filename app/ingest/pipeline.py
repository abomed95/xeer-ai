"""Pipeline d'ingestion du corpus djibouti_law, partagé par la CLI et le worker.

  contrôle des métadonnées → extraction (PDF natif / OCR Tesseract, DOCX, TXT,
  HTML) → détection de langue → découpage Livre/Titre/Chapitre/Section/Article
  → filtre anti-injection (signalement, jamais de suppression) → embeddings →
  enregistrement en pending_review.

Le fichier original est conservé AVANT l'appel (storage) : `process` reçoit son
contenu et sa clé de stockage.
"""
import hashlib
import re
from collections.abc import Callable
from datetime import date

from app import config
from app.ingest import formats, law_parser, pdf
from app.rag import law_store
from app.rag.embeddings import get_embedder, to_pgvector
from app.safety import injection_filter

DOCUMENT_TYPES = ("constitution", "code", "loi", "ordonnance", "decret", "arrete", "traite")
DOCUMENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,99}$")


class IngestError(Exception):
    def __init__(self, message: str, stage: str = "validation") -> None:
        super().__init__(message)
        self.stage = stage


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iso_date(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise IngestError(f"Date invalide « {value} » (format AAAA-MM-JJ).") from exc


def check_meta(meta: law_store.DocumentMeta) -> None:
    if not DOCUMENT_ID_RE.match(meta.document_id or ""):
        raise IngestError("document_id : minuscules, chiffres, . _ - (2 à 100 caractères).")
    if not (meta.title or "").strip():
        raise IngestError("Titre obligatoire.")
    if meta.document_type not in DOCUMENT_TYPES:
        raise IngestError(f"document_type inconnu (attendu : {', '.join(DOCUMENT_TYPES)}).")
    blob = f"{meta.title} {meta.official_reference or ''} {meta.document_id}".lower()
    if "ohada" in blob:
        # CLAUDE.md : Djibouti n'est pas membre de l'OHADA.
        raise IngestError("Djibouti n'est pas membre de l'OHADA : les Actes uniformes OHADA "
                          "sont exclus du corpus djibouti_law.")
    for field in ("publication_date", "effective_from", "effective_to"):
        setattr(meta, field, iso_date(getattr(meta, field)))


def check_content(filename: str, data: bytes, max_mb: int) -> str:
    """Taille et format (extension + signature). Renvoie l'extension normalisée."""
    if not data:
        raise IngestError("Fichier vide.")
    if len(data) > max_mb * 1024 * 1024:
        raise IngestError(f"Fichier trop volumineux ({len(data) / 1e6:.1f} Mo > {max_mb} Mo).")
    try:
        return formats.detect_format(filename, data)
    except formats.FormatError as exc:
        raise IngestError(str(exc)) from exc


def prepare_units(parsed: law_parser.ParseResult, title: str, *, has_pages: bool = True
                  ) -> list[dict]:
    units = []
    for a in parsed.articles:
        units.append({
            "position": a.position, "article_number": a.article_number,
            "article_label": a.article_label, "chunk_index": a.chunk_index,
            "chunk_count": a.chunk_count, "book": a.book, "title_heading": a.title_heading,
            "chapter": a.chapter, "section": a.section, "breadcrumb": a.breadcrumb(title),
            "text": a.text, "indexed_text": a.indexed_text(title),
            # DOCX / TXT / HTML : pas de pagination réelle, donc pas de numéro de page.
            "page_number": a.page_number if has_pages else None,
            "page_end": a.page_end if has_pages else None,
            "amendment_references": a.amendment_references,
            "checksum": hashlib.sha256(a.text.encode("utf-8")).hexdigest(),
        })
    return units


def scan_units(units: list[dict], detector: injection_filter.InjectionDetector | None) -> int:
    """Ajoute `injection_flags` à chaque unité ; renvoie le nombre d'unités signalées."""
    if detector is None:
        for u in units:
            u["injection_flags"] = []
        return 0
    try:
        results = detector.scan_many([u["text"] for u in units])
    except Exception as exc:  # noqa: BLE001 — un détecteur en panne bloque l'import
        raise IngestError(f"Filtre anti-injection indisponible : {exc}", stage="injection_filter"
                          ) from exc
    for u, found in zip(units, results):
        u["injection_flags"] = [f.to_dict() for f in found]
    return sum(1 for u in units if u["injection_flags"])


def process(*, filename: str, data: bytes, meta: law_store.DocumentMeta, actor: str,
            version_label: str | None, storage_key: str | None, dry_run: bool = False,
            allow_ocr: bool = True, embedder=None, detector="default",
            progress: Callable[[str], None] | None = None) -> dict:
    step = progress or (lambda _stage: None)
    check_meta(meta)
    ext = check_content(filename, data, config.LAW_MAX_FILE_MB)
    checksum = sha256_bytes(data)

    step("extraction")
    try:
        ext, pages, extraction = formats.extract(filename, data, ocr_lang=config.LAW_OCR_LANG,
                                                 allow_ocr=allow_ocr)
    except (ValueError, OSError) as exc:
        raise IngestError(str(exc), stage="extraction") from exc
    language = pdf.detect_language("\n".join(t for _, t in pages))

    step("parsing")
    parsed = law_parser.parse(pages, max_tokens=config.LAW_MAX_ARTICLE_TOKENS)
    report = {**parsed.report, **extraction, "detected_language": language,
              "file_size": len(data), "checksum": checksum}
    if not extraction["has_pages"]:
        report["pages_without_text"] = []
    warnings = []
    if language != meta.language:
        warnings.append(f"Langue détectée « {language} », déclarée « {meta.language} ».")
    if report["missing_numbers"] or report["duplicate_numbers"]:
        warnings.append("Numéros d'articles manquants ou en double : vérifier l'OCR et le découpage.")
    if extraction["pages_without_text_layer"]:
        if extraction["format"] == "pdf" and not extraction["ocr_available"]:
            warnings.append("Pages sans couche texte et OCR indisponible "
                            "(pytesseract + tesseract-ocr-fra).")
        else:
            warnings.append("Pages restées sans texte après extraction / OCR : "
                            f"{extraction['pages_without_text_layer']}.")
    if report["articles_detected"] == 0:
        warnings.append("Aucun article détecté.")

    units = prepare_units(parsed, meta.title, has_pages=extraction["has_pages"])
    step("injection_filter")
    if detector == "default":
        detector = injection_filter.build_detector()
    flagged = scan_units(units, detector)
    report["injection_flagged_units"] = flagged
    report["injection_detector"] = getattr(detector, "name", None)
    if flagged:
        warnings.append(f"{flagged} unité(s) signalée(s) par le filtre anti-injection : "
                        "à examiner avant publication.")
    report["warnings"] = warnings

    if dry_run:
        return {"dry_run": True, "report": report, "sample": [u["breadcrumb"] for u in units[:10]]}
    if report["articles_detected"] == 0:
        raise IngestError("Aucun article détecté : rien n'est enregistré. Voir le rapport.",
                          stage="parsing")

    step("embeddings")
    embedder = embedder or get_embedder()
    vectors = embedder.embed_documents([u["indexed_text"] for u in units])
    for unit, vector in zip(units, vectors):
        unit["embedding"] = to_pgvector(vector)

    step("store")
    result = law_store.store_ingestion(
        meta=meta, version_label=version_label, source_file=storage_key or "",
        original_filename=filename, checksum=checksum, file_size=len(data),
        page_count=extraction["page_count"], language=language, report=report,
        articles=units, embedding_model=embedder.model, actor=actor, file_format=ext.lstrip("."))
    return {**result, "report": report}
