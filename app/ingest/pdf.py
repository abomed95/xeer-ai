"""Extraction du texte d'un PDF, page par page, avec OCR de secours.

pypdfium2 (PDFium, licences Apache-2.0 / BSD-3) pour la couche texte et le
rendu des pages, Tesseract (pytesseract) pour les pages scannées.

Pourquoi pas PyMuPDF, déjà utilisé par scripts/extract_text.py ? Il est sous
licence AGPL. Depuis la phase 4, l'ingestion tourne DANS le service (dépôt par
l'interface d'administration) : un composant AGPL dans un service en ligne
crée des obligations de publication du code. PyMuPDF reste cantonné au script
hors ligne du Xeer.
"""
import io
import re
import shutil

MIN_TEXT_CHARS = 20


def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def _open(data: bytes):
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        # Mot de passe ou fichier corrompu : jamais de contournement.
        raise ValueError(f"PDF illisible ou protégé par mot de passe ({exc}).") from exc


def _page_text(page) -> str:
    textpage = page.get_textpage()
    try:
        return textpage.get_text_bounded() or ""
    finally:
        textpage.close()


def safe_scale(page, scale: float, max_px: int | None = None) -> float:
    """Échelle de rendu bornée : le plus grand côté de l'image ne dépasse pas max_px.

    Une page aux dimensions démesurées (fichier piégé) donnerait sinon une image
    de plusieurs gigaoctets en mémoire.
    """
    from app import config

    limit = max_px or config.PAGE_RENDER_MAX_PX
    width, height = page.get_size()
    largest = max(width, height, 1.0)
    return max(0.01, min(scale, limit / largest))


def render_page_png(data: bytes, page_number: int, *, scale: float = 1.5) -> bytes:
    """Image PNG d'une page (numérotée à partir de 1), pour l'écran de validation."""
    doc = _open(data)
    try:
        if not 1 <= page_number <= len(doc):
            raise ValueError(f"Page {page_number} hors du document ({len(doc)} pages).")
        page = doc[page_number - 1]
        image = page.render(scale=safe_scale(page, scale)).to_pil()
        out = io.BytesIO()
        image.save(out, format="PNG", optimize=True)
        return out.getvalue()
    finally:
        doc.close()


def page_count(data: bytes) -> int:
    doc = _open(data)
    try:
        return len(doc)
    finally:
        doc.close()


def _ocr(page, lang: str) -> str:
    import pytesseract

    image = page.render(scale=safe_scale(page, 300 / 72, 6000)).to_pil()
    return pytesseract.image_to_string(image, lang=lang)


def extract_pages(source, *, ocr_lang: str = "fra", allow_ocr: bool = True
                  ) -> tuple[list[tuple[int, str]], dict]:
    """[(numéro de page à partir de 1, texte)] et un résumé (pages OCR, sans texte).

    `source` : chemin du fichier ou contenu (bytes).
    """
    data = source if isinstance(source, (bytes, bytearray)) else open(source, "rb").read()
    doc = _open(bytes(data))
    pages: list[tuple[int, str]] = []
    ocr_pages: list[int] = []
    no_text: list[int] = []
    can_ocr = allow_ocr and ocr_available()
    try:
        from app import config

        if len(doc) > config.LAW_MAX_PDF_PAGES:
            raise ValueError(f"PDF de {len(doc)} pages : au-delà de la limite de "
                             f"{config.LAW_MAX_PDF_PAGES} pages (LAW_MAX_PDF_PAGES).")
        for index in range(len(doc)):
            page = doc[index]
            text = _page_text(page)
            if len(text.strip()) < MIN_TEXT_CHARS and can_ocr:
                text = _ocr(page, ocr_lang)
                ocr_pages.append(index + 1)
            if len(text.strip()) < MIN_TEXT_CHARS:
                no_text.append(index + 1)
            pages.append((index + 1, text))
    finally:
        doc.close()
    return pages, {"page_count": len(pages), "ocr_pages": ocr_pages,
                   "pages_without_text_layer": no_text, "ocr_available": ocr_available()}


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
