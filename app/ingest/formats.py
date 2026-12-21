"""Formats acceptés à l'import : PDF (natif ou scanné), DOCX, TXT, HTML.

Chaque format est reconnu par son extension ET par sa signature (contenu),
puis converti en pages de texte [(numéro, texte)] pour le parseur. Seul le PDF
a de vraies pages ; DOCX, TXT et HTML forment une seule « page » et leurs
articles n'ont pas de numéro de page.

DOCX et HTML sont lus avec la bibliothèque standard (zipfile, xml, html.parser) :
aucune dépendance de plus, aucun script ni macro exécuté.
"""
import html
import re
import zipfile
from html.parser import HTMLParser
from io import BytesIO
from xml.etree import ElementTree

from app.ingest import pdf

FORMATS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".html": "text/html",
    ".htm": "text/html",
}
MAX_DOCX_XML_BYTES = 50 * 1024 * 1024   # garde-fou contre les archives piégées


class FormatError(ValueError):
    pass


def detect_format(filename: str, data: bytes) -> str:
    """Extension normalisée (.pdf, .docx, .txt, .html), contenu vérifié."""
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == ".htm":
        ext = ".html"
    if ext not in FORMATS:
        raise FormatError("Formats acceptés : PDF, DOCX, TXT, HTML.")
    head = data[:1024]
    if ext == ".pdf":
        if not head.lstrip().startswith(b"%PDF-"):
            raise FormatError("Le contenu n'est pas un PDF (signature %PDF- absente).")
    elif ext == ".docx":
        if not head.startswith(b"PK"):
            raise FormatError("Le contenu n'est pas un fichier DOCX.")
        try:
            with zipfile.ZipFile(BytesIO(data)) as zf:
                if "word/document.xml" not in zf.namelist():
                    raise FormatError("DOCX sans word/document.xml.")
        except zipfile.BadZipFile as exc:
            raise FormatError("DOCX illisible.") from exc
    else:
        if head.startswith((b"%PDF-", b"PK")) or b"\x00" in head:
            raise FormatError("Le contenu ne correspond pas à un fichier texte.")
    return ext


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise FormatError("Encodage du texte non reconnu (UTF-8 ou Windows-1252 attendu).")


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def docx_text(data: bytes) -> str:
    with zipfile.ZipFile(BytesIO(data)) as zf:
        info = zf.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise FormatError("DOCX trop volumineux une fois décompressé.")
        xml = zf.read(info)
    # ElementTree ne résout pas les entités externes : pas d'attaque XXE.
    root = ElementTree.fromstring(xml)
    lines = []
    for para in root.iter(f"{_W}p"):
        parts = []
        for node in para.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag in (f"{_W}tab",):
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        lines.append("".join(parts))
    return "\n".join(lines)


class _HTMLText(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section",
              "article", "header", "footer", "table", "ul", "ol", "dt", "dd", "blockquote"}
    SKIP = {"script", "style", "noscript", "template", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_text(data: bytes) -> str:
    parser = _HTMLText()
    parser.feed(decode_text(data))
    text = html.unescape("".join(parser.parts))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def extract(filename: str, data: bytes, *, ocr_lang: str = "fra", allow_ocr: bool = True
            ) -> tuple[str, list[tuple[int, str]], dict]:
    """(format, pages, résumé d'extraction)."""
    ext = detect_format(filename, data)
    if ext == ".pdf":
        pages, info = pdf.extract_pages(data, ocr_lang=ocr_lang, allow_ocr=allow_ocr)
        return ext, pages, {**info, "format": "pdf", "has_pages": True}
    if ext == ".docx":
        text = docx_text(data)
    elif ext == ".html":
        text = html_text(data)
    else:
        text = decode_text(data).replace("\r\n", "\n")
    no_text = [] if len(text.strip()) >= pdf.MIN_TEXT_CHARS else [1]
    return ext, [(1, text)], {"page_count": None, "ocr_pages": [],
                              "pages_without_text_layer": no_text,
                              "ocr_available": pdf.ocr_available(),
                              "format": ext.lstrip("."), "has_pages": False}
