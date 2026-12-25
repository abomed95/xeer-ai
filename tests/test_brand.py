"""Identité visuelle (phase 14) : logo, icônes PWA/APK, favicon, carte de partage, exports."""
from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
PAGES = sorted(FRONT.glob("*.html"))


def _asset(url: str) -> Path:
    assert url.startswith("/"), url
    return FRONT / url.lstrip("/")


def test_svg_du_logo_sans_contenu_actif():
    svgs = list((FRONT / "assets").glob("*.svg")) + list((FRONT / "assets/brand").glob("*.svg"))
    assert len(svgs) >= 15
    for f in svgs:
        text = f.read_text(encoding="utf-8").lower()
        for bad in ("<script", "foreignobject", "href=\"http", "<image", " on", "@import"):
            if bad == " on":
                assert not re.search(r"\son[a-z]+\s*=", text), f
            else:
                assert bad not in text, f"{f.name} : {bad}"
        assert text.lstrip().startswith("<svg") and "viewbox" in text


def test_manifeste_et_icones():
    m = json.loads((FRONT / "manifest.webmanifest").read_text(encoding="utf-8"))
    by = {(i["src"], i["purpose"]) for i in m["icons"]}
    assert ("/assets/icon.svg", "any") in by and ("/assets/icon-maskable.svg", "maskable") in by
    for icon in m["icons"]:
        path = _asset(icon["src"])
        assert path.is_file(), icon["src"]
        if icon["type"] == "image/png":
            w, h = Image.open(path).size
            assert f"{w}x{h}" == icon["sizes"], icon
    # Icône maskable : plein cadre, sans transparence (zone sûre gérée par le système).
    assert Image.open(FRONT / "assets/icon-maskable-512.png").mode == "RGB"


def test_favicons_carte_de_partage_et_apple():
    assert Image.open(FRONT / "assets/favicon-32.png").size == (32, 32)
    assert Image.open(FRONT / "assets/favicon-16.png").size == (16, 16)
    assert Image.open(FRONT / "assets/apple-touch-icon.png").size == (180, 180)
    og = Image.open(FRONT / "assets/og-cover.jpg")
    assert og.format == "JPEG" and og.size == (1200, 675)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_chaque_page_a_le_favicon(page):
    html = page.read_text(encoding="utf-8")
    assert 'rel="icon" href="/assets/favicon.svg"' in html
    assert 'rel="apple-touch-icon" href="/assets/apple-touch-icon.png"' in html
    for href in re.findall(r'<link rel="(?:icon|apple-touch-icon)" href="([^"]+)"', html):
        assert _asset(href).is_file(), href


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_logo_dans_les_en_tetes(page):
    html = page.read_text(encoding="utf-8")
    assert "brand-badge" not in html and "⚖️</span>Xeer" not in html
    for tag in re.findall(r'<a class="brand[^"]*"[^>]*>.*?</a>', html, re.S):
        imgs = re.findall(r'<img [^>]*src="([^"]+)"[^>]*>', tag)
        assert imgs, tag
        assert all(_asset(src).is_file() for src in imgs)
        # Un seul texte alternatif « Xeer AI » par lien : les doublons sont décoratifs (alt="").
        assert len(re.findall(r'alt="Xeer AI"', tag)) == 1, tag


@pytest.mark.parametrize("name", ["org.html", "watch.html", "app.html", "index.html",
                                  "library.html", "admin.html"])
def test_pages_principales_ont_le_logo(name):
    html = (FRONT / name).read_text(encoding="utf-8")
    assert re.search(r'<a class="brand[^"]*"[^>]*>\s*<img class="brand-logo', html)
    if name in ("org.html", "watch.html", "app.html"):  # thème clair/sombre
        assert "logo-couleur-fond-blanc.svg" in html and "logo-couleur-fond-sombre.svg" in html


def test_service_worker_met_le_logo_en_cache():
    sw = (FRONT / "sw.js").read_text(encoding="utf-8")
    # v9 = nouveau logo (phase 14) ; toute version ultérieure l'inclut.
    assert int(re.search(r'CACHE_NAME = "xeer-ai-v(\d+)"', sw).group(1)) >= 9
    shell = re.search(r"const SHELL = \[(.*?)\];", sw, re.S).group(1)
    for url in re.findall(r'"(/assets/[^"]+)"', shell):
        assert _asset(url).is_file(), url
    assert "/assets/brand/logo-couleur-fond-blanc.svg" in shell


def test_sources_du_logo_archivees():
    logo = ROOT / "docs/brand/logo"
    assert (logo / "LISEZMOI.md").is_file()
    for name in ("logo-couleur-fond-sombre.svg", "symbole-couleur-fond-sombre.svg", "icon.svg"):
        assert (logo / name).read_bytes() == (
            (FRONT / "assets" / name) if name == "icon.svg" else (FRONT / "assets/brand" / name)
        ).read_bytes()


# --------------------------------------------------------------------------
# Exports de la génération documentaire
# --------------------------------------------------------------------------
def _content():
    sys.path.insert(0, str(ROOT / "tests"))
    from test_drafting import _content as c

    return c()


def test_logo_dans_le_docx_avec_le_marquage():
    from docx import Document

    from app.drafting import export

    assert export.LOGO.is_file()
    doc = Document(io.BytesIO(export.to_docx(_content())))
    header = doc.sections[0].header
    xml = header._element.xml
    assert "<pic:pic" in xml or "graphicData" in xml
    assert header.paragraphs[0].text == "PROJET À VALIDER PAR UN AVOCAT"


def test_logo_dans_le_pdf_avec_le_marquage():
    import pypdfium2 as pdfium

    from app.drafting import export

    data = export.to_pdf(_content())
    assert b"/Subtype /Image" in data
    pdf = pdfium.PdfDocument(data)
    try:
        for i in range(len(pdf)):
            assert "PROJET À VALIDER" in pdf[i].get_textpage().get_text_range().upper()
    finally:
        pdf.close()


def test_export_sans_logo_reste_valide(monkeypatch, tmp_path):
    from app.drafting import export

    monkeypatch.setattr(export, "LOGO", tmp_path / "absent.png")
    assert export.to_pdf(_content()).startswith(b"%PDF")
    assert export.to_docx(_content())[:2] == b"PK"
