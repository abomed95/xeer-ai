"""Accessibilité et performance (phase 17) : garde-fous statiques et en-têtes HTTP.

L'audit complet (axe-core, WCAG 2.1 A/AA, clair/sombre, mobile) se rejoue à la main :
voir docs/ACCESSIBILITY.md. Ces tests figent ce qu'on peut vérifier sans navigateur,
sur le HTML servi (hors scripts) :
- langue déclarée, un seul <main>, lien d'évitement vers une cible existante, un h1 ;
- images avec texte alternatif, champs de formulaire nommés ;
- compression des fichiers statiques (jamais de l'API), politique de cache.
"""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

import pytest

FRONT = Path(__file__).resolve().parents[1] / "frontend"
PAGES = sorted(p.name for p in FRONT.glob("*.html"))


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth_script = 0
        self.lang = None
        self.mains = 0
        self.ids: set[str] = set()
        self.skip_targets: list[str] = []
        self.h1 = 0
        self.images_without_alt: list[str] = []
        self.label_for: set[str] = set()
        self.controls: list[dict] = []
        self.label_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript"):
            self.depth_script += 1
            return
        if self.depth_script:
            return
        if tag == "html":
            self.lang = a.get("lang")
        if "id" in a:
            self.ids.add(a["id"])
        if tag == "main":
            self.mains += 1
        if tag == "a" and "skip-link" in (a.get("class") or ""):
            self.skip_targets.append(a.get("href", ""))
        if tag == "h1":
            self.h1 += 1
        if tag == "img" and "alt" not in a:
            self.images_without_alt.append(a.get("src", "?"))
        if tag == "label":
            self.label_depth += 1
            if a.get("for"):
                self.label_for.add(a["for"])
        if tag in ("input", "select", "textarea") and a.get("type") not in (
                "hidden", "submit", "button"):
            self.controls.append({**a, "_tag": tag, "_wrapped": self.label_depth > 0})

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.depth_script = max(0, self.depth_script - 1)
        elif tag == "label" and not self.depth_script:
            self.label_depth = max(0, self.label_depth - 1)


def _parse(name: str) -> _Page:
    page = _Page()
    page.feed((FRONT / name).read_text(encoding="utf-8"))
    return page


@pytest.mark.parametrize("name", PAGES)
def test_structure_de_page(name):
    p = _parse(name)
    assert p.lang, f"{name} : <html lang> manquant"
    assert p.mains == 1, f"{name} : {p.mains} élément(s) <main> (un seul attendu)"
    assert p.h1 >= 1, f"{name} : aucun h1"
    assert p.skip_targets, f"{name} : lien d'évitement absent"
    for href in p.skip_targets:
        assert href.startswith("#") and href[1:] in p.ids, f"{name} : cible {href} introuvable"


@pytest.mark.parametrize("name", PAGES)
def test_images_et_champs_nommes(name):
    p = _parse(name)
    assert not p.images_without_alt, f"{name} : images sans alt {p.images_without_alt}"
    unnamed = [c.get("id") or c.get("name") or c["_tag"] for c in p.controls
               if not (c.get("aria-label") or c.get("aria-labelledby") or c["_wrapped"]
                       or (c.get("id") and c["id"] in p.label_for)
                       # Toléré par WCAG pour un champ simple ; préférer une étiquette.
                       or (c["_tag"] != "select" and c.get("placeholder")))]
    assert not unnamed, f"{name} : champs sans nom accessible {unnamed}"


def test_compression_des_statiques_jamais_de_l_api(client):
    r = client.get("/assets/theme.css", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("content-encoding") == "gzip"
    assert r.headers["cache-control"] == "public, max-age=3600"
    assert "text/css" in r.headers["content-type"] and len(r.content) > 1000
    page = client.get("/app.html", headers={"Accept-Encoding": "gzip"})
    assert page.headers.get("content-encoding") == "gzip"
    assert page.headers["cache-control"] == "no-cache"
    api = client.get("/api/billing/plans", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in api.headers                 # BREACH : pas sur l'API
    assert api.headers["cache-control"] == "no-store"
    png = client.get("/assets/icon-512.png", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in png.headers                 # déjà compressé


def test_service_worker_et_manifeste_toujours_revalides(client):
    for path in ("/sw.js", "/manifest.webmanifest", "/"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
