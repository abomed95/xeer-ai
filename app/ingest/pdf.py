"""Extraction du texte d'un PDF, page par page, avec OCR de secours.

Outils DÉJÀ utilisés par le projet pour le Xeer (scripts/extract_text.py) :
PyMuPDF pour la couche texte, Tesseract (pytesseract) pour les pages scannées.
Dépendances de requirements-scripts.txt : la CLI d'ingestion tourne sur un
poste d'administration, pas dans l'image de l'API.
"""
import io
import re
import shutil

MIN_TEXT_CHARS = 20


class OcrUnavailable(RuntimeError):
    pass


def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def _ocr_page(page, lang: str) -> str:
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=300)
    image = Image.open(io.BytesIO(pix.tobytes("png")))
    return pytesseract.image_to_string(image, lang=lang)


def extract_pages(path: str, *, ocr_lang: str = "fra", allow_ocr: bool = True
                  ) -> tuple[list[tuple[int, str]], dict]:
    """[(numéro de page à partir de 1, texte)] et un résumé (pages OCR, sans texte)."""
    import pymupdf

    pages: list[tuple[int, str]] = []
    ocr_pages: list[int] = []
    no_text: list[int] = []
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            # Jamais de contournement d'une protection : le document est refusé.
            raise ValueError("PDF protégé par mot de passe : refusé.")
        for index, page in enumerate(doc, start=1):
            text = page.get_text("text") or ""
            if len(text.strip()) < MIN_TEXT_CHARS and allow_ocr:
                if not ocr_available():
                    no_text.append(index)
                else:
                    text = _ocr_page(page, ocr_lang)
                    ocr_pages.append(index)
            if len(text.strip()) < MIN_TEXT_CHARS:
                if index not in no_text:
                    no_text.append(index)
            pages.append((index, text))
    return pages, {"page_count": len(pages), "ocr_pages": ocr_pages,
                   "pages_without_text_layer": sorted(set(no_text)),
                   "ocr_available": ocr_available()}


_FR = {"le", "la", "les", "des", "du", "de", "et", "est", "dans", "par", "pour", "une", "un",
       "au", "aux", "sur", "qui", "que", "en", "sont", "article", "loi", "présente"}
_EN = {"the", "of", "and", "is", "in", "to", "by", "for", "shall", "be", "this", "article",
       "law", "with", "on", "are"}


def detect_language(text: str) -> str | None:
    """'fr', 'en', 'ar' ou None : contrôle de cohérence, pas un classifieur."""
    sample = text[:20000]
    arabic = len(re.findall(r"[\u0600-\u06FF]", sample))
    latin = len(re.findall(r"[A-Za-zÀ-ÿ]", sample))
    if arabic > latin:
        return "ar"
    words = re.findall(r"[a-zà-ÿ']+", sample.lower())
    if not words:
        return None
    fr = sum(w in _FR for w in words)
    en = sum(w in _EN for w in words)
    if max(fr, en) < 0.05 * len(words):
        return None
    return "fr" if fr >= en else "en"
