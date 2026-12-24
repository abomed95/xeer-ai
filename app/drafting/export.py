"""Export DOCX (python-docx) et PDF (reportlab) d'un projet généré.

Le marquage « Projet à valider par un avocat » figure en en-tête de CHAQUE
page, dans un encadré sous le titre, et la mention « Outil d'aide à la
recherche. Ne constitue pas un avis juridique. » en pied de page. Les faits
fournis par l'utilisateur sont recopiés tels quels sous un titre qui les dit
non vérifiés. Rien n'est complété : un champ vide devient « [à compléter] ».
Le logo Xeer AI figure en haut à gauche de chaque page s'il est présent dans
l'image ; le marquage, lui, est toujours écrit.
"""
import io
import re
from pathlib import Path
from xml.sax.saxutils import escape

from app.drafting.generator import LETTER_CLOSING, LETTER_OPENING, PLACEHOLDER

BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
# Logo horizontal, version pour fond blanc (rendu PNG du SVG de docs/brand/logo).
LOGO = Path(__file__).with_name("assets") / "logo-xeer-ai.png"
LOGO_RATIO = 202 / 900  # hauteur / largeur du PNG


def blocks(body: str) -> list[tuple[str, str]]:
    """Markdown minimal → [("p" | "li", texte)] (paragraphes et puces)."""
    out: list[tuple[str, str]] = []
    para: list[str] = []

    def flush():
        if para:
            out.append(("p", " ".join(para)))
            para.clear()

    for line in body.splitlines():
        if not line.strip():
            flush()
        elif BULLET_RE.match(line):
            flush()
            out.append(("li", BULLET_RE.sub("", line).strip()))
        elif line.lstrip().startswith("#"):
            flush()
            out.append(("p", line.lstrip("# ").strip()))
        else:
            para.append(line.strip())
    flush()
    return out


def _runs(text: str) -> list[tuple[str, bool]]:
    """[(texte, gras)] d'après **…**."""
    out, pos = [], 0
    for m in BOLD_RE.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], False))
        out.append((m.group(1), True))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], False))
    return out


def filename(content: dict, ext: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "-", content["type_label"].encode("ascii", "ignore")
                  .decode()).strip("-").lower() or "projet"
    return f"{base}-{content.get('generated_on', '')}-projet.{ext}"


def _header_lines(content: dict) -> list[tuple[str, str]]:
    """[(étiquette, valeur)] affichés avant les sections."""
    lines = [("Type", content["type_label"]), ("Généré le", content.get("generated_on") or ""),
             ("Objet (formulé par l'utilisateur)", content["subject"])]
    if content.get("template"):
        lines.insert(1, ("Modèle", content["template"]["label"]))
    if content["doc_type"] == "courrier":
        lines = [("Expéditeur", content.get("sender") or PLACEHOLDER),
                 ("Destinataire", content.get("recipient") or PLACEHOLDER),
                 ("Date", PLACEHOLDER)] + lines
    return lines


def _sections(content: dict):
    """Sections dans l'ordre d'affichage ; pour un courrier, corps encadré des formules."""
    for i, sec in enumerate(content["sections"], start=1):
        body = sec["body"] or "(section vide)"
        if content["doc_type"] == "courrier" and i == 2:
            body = f"{LETTER_OPENING}\n\n{body}\n\n{LETTER_CLOSING}\n\n[signature à compléter]"
        yield f"{i}. {sec['title']}", body


# --------------------------------------------------------------------------
# DOCX
# --------------------------------------------------------------------------
def to_docx(content: dict) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt, RGBColor

    red = RGBColor(0x9B, 0x1C, 0x1C)
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    section = doc.sections[0]
    head = section.header.paragraphs[0]
    head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = head.add_run(content["mark"].upper())
    r.bold, r.font.size, r.font.color.rgb = True, Pt(9), red
    if LOGO.is_file():  # sous le marquage, qui reste la première ligne de chaque page
        section.header.add_paragraph().add_run().add_picture(str(LOGO), width=Mm(30))
    foot = section.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = foot.add_run(f"{content['notice']} — {content['mark']}.")
    r.font.size = Pt(8)

    doc.add_heading(content["title"], level=1)
    box = doc.add_table(rows=1, cols=1)
    box.style = "Table Grid"
    cell = box.rows[0].cells[0].paragraphs[0]
    r = cell.add_run(f"{content['mark'].upper()}. ")
    r.bold, r.font.color.rgb = True, red
    cell.add_run("Document généré automatiquement à partir des textes du corpus. Il doit être "
                 "relu, complété et validé par un avocat avant tout usage. "
                 f"{content['notice']}")
    for label, value in _header_lines(content):
        p = doc.add_paragraph()
        p.add_run(f"{label} : ").bold = True
        p.add_run(value)
    if content.get("facts"):
        doc.add_heading("Faits communiqués par l'utilisateur (non vérifiés)", level=2)
        for line in content["facts"].splitlines():
            if line.strip():
                doc.add_paragraph(line.strip())
    for title, body in _sections(content):
        doc.add_heading(title, level=2)
        for kind, text in blocks(body):
            p = doc.add_paragraph(style="List Bullet" if kind == "li" else None)
            for chunk, bold in _runs(text):
                p.add_run(chunk).bold = bold
    if content.get("status_notes"):
        doc.add_heading("Statuts des textes à vérifier", level=2)
        for note in content["status_notes"]:
            doc.add_paragraph(note, style="List Bullet")
    p = doc.add_paragraph()
    p.add_run(content["notice"]).italic = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------
def _pdf_text(text: str) -> str:
    """Échappe le texte pour reportlab, puis rétablit le gras **…**."""
    return "".join(f"<b>{escape(t)}</b>" if bold else escape(t) for t, bold in _runs(text))


def to_pdf(content: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        ListFlowable,
        ListItem,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    red = colors.HexColor("#9B1C1C")
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName="Helvetica", fontSize=10.5,
                          leading=14.5, spaceAfter=5)
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=15,
                        leading=19, textColor=colors.HexColor("#101B2D"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                        leading=15, spaceBefore=10, textColor=colors.HexColor("#101B2D"))
    notice = ParagraphStyle("notice", parent=body, fontSize=9.5, leading=13)

    def frame(canvas, doc_):
        canvas.saveState()
        if LOGO.is_file():
            w = 28 * mm
            canvas.drawImage(str(LOGO), 18 * mm, A4[1] - 15 * mm, width=w, height=w * LOGO_RATIO,
                             mask="auto")
        canvas.setFont("Helvetica-Bold", 8.5)
        canvas.setFillColor(red)
        canvas.drawCentredString(A4[0] / 2, A4[1] - 12 * mm, content["mark"].upper())
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#5B6778"))
        canvas.drawCentredString(A4[0] / 2, 10 * mm,
                                 f"{content['notice']} — {content['mark']}. — page {doc_.page}")
        canvas.restoreState()

    story = [Paragraph(escape(content["title"]), h1)]
    box = Table([[Paragraph(
        f"<font color='#9B1C1C'><b>{escape(content['mark'].upper())}.</b></font> "
        "Document généré automatiquement à partir des textes du corpus. Il doit être relu, "
        f"complété et validé par un avocat avant tout usage. {escape(content['notice'])}",
        notice)]], colWidths=[170 * mm])
    box.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, red),
                             ("LEFTPADDING", (0, 0), (-1, -1), 6),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    story += [box, Spacer(1, 6)]
    for label, value in _header_lines(content):
        story.append(Paragraph(f"<b>{escape(label)} :</b> {escape(value)}", body))
    if content.get("facts"):
        story.append(Paragraph("Faits communiqués par l'utilisateur (non vérifiés)", h2))
        story += [Paragraph(escape(line.strip()), body)
                  for line in content["facts"].splitlines() if line.strip()]

    def add_blocks(text: str):
        items: list = []
        for kind, chunk in blocks(text):
            if kind == "li":
                items.append(ListItem(Paragraph(_pdf_text(chunk), body), leftIndent=12))
                continue
            if items:
                story.append(ListFlowable(items, bulletType="bullet", start="•", leftIndent=12))
                items = []
            story.append(Paragraph(_pdf_text(chunk), body))
        if items:
            story.append(ListFlowable(items, bulletType="bullet", start="•", leftIndent=12))

    for title, text in _sections(content):
        story.append(Paragraph(escape(title), h2))
        add_blocks(text)
    if content.get("status_notes"):
        story.append(Paragraph("Statuts des textes à vérifier", h2))
        add_blocks("\n".join(f"- {n}" for n in content["status_notes"]))
    story += [Spacer(1, 8), Paragraph(f"<i>{escape(content['notice'])}</i>", notice)]

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=20 * mm, bottomMargin=18 * mm, title=content["title"],
                      author="XEER AI (projet généré)").build(story, onFirstPage=frame,
                                                              onLaterPages=frame)
    return buf.getvalue()
