"""Consultation des sources citées par une réponse (phase 5).

Xeer Ciise : page du corpus numérisé, sous forme de texte (data/pages/clean,
la base même de l'index) et, si XEER_SOURCE_PDF est présent sur le serveur,
image de la page du PDF source. Les numéros de page du corpus sont ceux du PDF
(page_001.txt = page 1).

Droit de Djibouti : article PUBLIÉ du corpus public (organization_id NULL) et
image de sa page dans l'original PDF. Un article non publié, ou d'une
organisation, n'est jamais servi ici : seule la bibliothèque (rôles dédiés) y
accède.

Les images sont rendues côté serveur (PNG) : la CSP interdit cadres et objets.
"""
import re
from functools import lru_cache
from threading import Lock

from app import config, database
from app.database import get_db

_PAGE_RE = re.compile(r"^\d{1,4}$")
_pdf_lock = Lock()


class SourceNotFound(Exception):
    pass


def law_available() -> bool:
    return config.LAW_ENGINE_ENABLED and database.IS_POSTGRES


def can_view(engine: str, page: str | None, file_format: str | None = None) -> bool:
    """Une source peut-elle s'ouvrir dans la visionneuse ? (calcul sans E/S lourde)"""
    if engine == "xeer":
        return bool(page) and _PAGE_RE.match(str(page)) is not None \
            and xeer_page_path(int(page)) is not None
    if engine == "law":
        return law_available()
    return False


def xeer_page_path(page: int):
    if not 1 <= page <= 9999:
        return None
    path = config.XEER_PAGES_DIR / f"page_{page:03d}.txt"
    return path if path.is_file() else None


def xeer_pdf_available() -> bool:
    return config.XEER_SOURCE_PDF.is_file()


def xeer_page(page: int) -> dict:
    path = xeer_page_path(page)
    if path is None:
        raise SourceNotFound(f"Page {page} absente du corpus Xeer Ciise.")
    return {
        "engine": "xeer",
        "page": page,
        "text": path.read_text(encoding="utf-8", errors="ignore").strip(),
        "image": xeer_pdf_available(),
        "corpus": "Xeer Ciise — corpus numérisé",
    }


@lru_cache(maxsize=1)
def _xeer_pdf(path: str, mtime: float):
    import pypdfium2 as pdfium

    return pdfium.PdfDocument(path)


def xeer_page_png(page: int) -> bytes:
    import io

    if not xeer_pdf_available():
        raise SourceNotFound("PDF source du Xeer Ciise non déployé sur ce serveur.")
    path = config.XEER_SOURCE_PDF
    with _pdf_lock:  # pdfium n'est pas sûr entre threads
        doc = _xeer_pdf(str(path), path.stat().st_mtime)
        if not 1 <= page <= len(doc):
            raise SourceNotFound(f"Page {page} hors du PDF ({len(doc)} pages).")
        from app.ingest.pdf import safe_scale

        pdf_page = doc[page - 1]
        image = pdf_page.render(scale=safe_scale(pdf_page, 1.5)).to_pil()
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


_LAW_ARTICLE_SQL = (
    "SELECT a.id, a.article_number, a.article_label, a.breadcrumb, a.text, a.page_number, "
    "a.page_end, a.legal_status, a.effective_from, a.effective_to, a.version_id, "
    "d.document_id, d.title, d.document_type, d.official_reference, d.issuing_authority, "
    "d.publication_date, d.source_url, v.version_label, v.file_format "
    "FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id "
    "JOIN legal_document_versions v ON v.id = a.version_id "
    "WHERE a.id = ? AND a.validation_status = 'published' AND a.organization_id IS NULL "
    "AND d.organization_id IS NULL"
)


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def law_article(article_id: int) -> dict:
    if not law_available():
        raise SourceNotFound("Moteur Droit de Djibouti désactivé.")
    with get_db() as db:
        row = db.execute(_LAW_ARTICLE_SQL, (article_id,)).fetchone()
    if row is None:
        raise SourceNotFound("Article introuvable ou non publié.")
    r = dict(row)
    for key in ("effective_from", "effective_to", "publication_date"):
        r[key] = _iso(r[key])
    r["engine"] = "law"
    r["image"] = (r["file_format"] in (None, "pdf")) and bool(r["page_number"])
    return r


def law_version_is_public(version_id: int) -> bool:
    """Vrai si la version porte au moins un article publié du corpus public."""
    if not law_available():
        return False
    with get_db() as db:
        row = db.execute(
            "SELECT 1 AS ok FROM legal_articles a JOIN legal_documents d ON d.id = a.document_id "
            "WHERE a.version_id = ? AND a.validation_status = 'published' "
            "AND a.organization_id IS NULL AND d.organization_id IS NULL LIMIT 1",
            (version_id,)).fetchone()
    return row is not None
