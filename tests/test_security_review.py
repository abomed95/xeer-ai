"""Audit de sécurité (phase 15) : garde-fous de non-régression.

- surface anonyme : seules les routes publiques prévues répondent sans jeton ;
- compte client ordinaire : aucune route d'administration, de bibliothèque ou de
  gestion d'organisation ne lui répond ;
- limites de débit présentes sur les routes coûteuses ou sensibles ;
- fichiers piégés : PDF à pages innombrables, page aux dimensions démesurées ;
- journal d'export : pas d'inscription sur la conversation ou l'analyse d'autrui ;
- dépendances : fichiers requirements installables et cohérents entre eux.
"""
from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path

import pytest

from app import config
from tests.pdf_maker import make_pdf

ROOT = Path(__file__).resolve().parents[1]

# Routes qui répondent SANS authentification, et pourquoi.
PUBLIC_ROUTES = {
    ("GET", "/api/health"),                     # sonde de vivacité Cloud Run
    ("GET", "/api/health/ready"),               # sonde de démarrage
    ("GET", "/api/public/overview"),            # page d'accueil (phase 11)
    ("GET", "/api/billing/plans"),              # tarifs publics
    ("GET", "/api/engines"),                    # liste des moteurs (sans donnée)
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/register"),
    ("POST", "/api/billing/org-lead"),          # formulaire de contact organisation
    ("POST", "/api/billing/webhook/{provider_id}"),  # signé HMAC par le prestataire
}

# Routes qu'un compte client ordinaire (rôle user, sans organisation) peut appeler.
USER_ROUTES = {
    ("GET", "/api/auth/me"), ("PUT", "/api/auth/password"), ("PUT", "/api/auth/profile"),
    ("GET", "/api/billing/history"), ("POST", "/api/billing/checkout"),
    ("POST", "/api/billing/confirm"),
    ("POST", "/api/chat/ask"), ("GET", "/api/chat/conversations"),
    ("GET", "/api/chat/conversations/{conv_id}"), ("DELETE", "/api/chat/conversations/{conv_id}"),
    ("POST", "/api/chat/messages/{message_id}/feedback"),
    ("POST", "/api/xeer/chat"), ("POST", "/api/law/chat"), ("POST", "/api/comparison/chat"),
    ("GET", "/api/org"), ("POST", "/api/org/invitations/accept"),
    ("GET", "/api/workspaces"),               # préréglages publics, sans donnée client
    ("POST", "/api/audit-logs/events"),
    ("GET", "/api/sources/xeer/pages/{page}"), ("GET", "/api/sources/xeer/pages/{page}.png"),
    ("GET", "/api/sources/law/articles/{article_id}"),
    ("GET", "/api/sources/law/versions/{version_id}/pages/{page}.png"),
    ("GET", "/api/watch/status"), ("GET", "/api/watch/alerts"),
    ("GET", "/api/watch/alerts/{alert_id}"), ("POST", "/api/watch/alerts/read-all"),
    ("GET", "/api/watch/follows"), ("POST", "/api/watch/follows"),
    ("GET", "/api/watch/follows/by-article/{article_id}"),
    ("DELETE", "/api/watch/follows/{follow_id}"),
    ("PUT", "/api/watch/email"),              # consentement aux emails de veille (phase 18)
} | PUBLIC_ROUTES

# Routes coûteuses (LLM, rendu, import) ou sensibles : limite de débit obligatoire.
RATE_LIMITED = {
    ("POST", "/api/auth/login"), ("POST", "/api/auth/register"),
    ("PUT", "/api/auth/password"),
    ("POST", "/api/chat/ask"), ("POST", "/api/comparison/chat"),
    ("POST", "/api/xeer/chat"), ("POST", "/api/law/chat"),
    ("POST", "/api/org/documents/{document_id}/analyses"), ("POST", "/api/org/drafts"),
    ("POST", "/api/org/documents"), ("POST", "/api/library/upload"),
    ("POST", "/api/org/invitations"), ("POST", "/api/org/invitations/accept"),
    ("POST", "/api/audit-logs/events"), ("POST", "/api/billing/checkout"),
    ("POST", "/api/billing/webhook/{provider_id}"), ("POST", "/api/billing/org-lead"),
    ("GET", "/api/sources/xeer/pages/{page}.png"),
    ("GET", "/api/sources/law/versions/{version_id}/pages/{page}.png"),
    ("GET", "/api/library/versions/{version_id}/pages/{page}.png"),
    ("POST", "/api/admin/email/test"),        # envoi SMTP réel (phase 18)
}


def _routes(app):
    out = []
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            if method in ("get", "post", "put", "patch", "delete"):
                out.append((method.upper(), path))
    return sorted(out)


def _call(client, method, path, headers=None):
    url = re.sub(r"\{[^}]+\}", "1", path)
    return client.request(method, url, headers=headers or {},
                          json={} if method in ("POST", "PUT", "PATCH") else None)


@pytest.fixture
def all_features(monkeypatch):
    monkeypatch.setattr(config, "LAW_LIBRARY_ENABLED", True)
    monkeypatch.setattr(config, "REGULATORY_WATCH_ENABLED", True)
    monkeypatch.setattr(config, "RATE_LIMIT_ENABLED", False)


def test_listes_a_jour(client):
    """Chaque route citée ici existe : une route renommée ne passe pas inaperçue."""
    routes = set(_routes(client.app))
    for name, listed in (("PUBLIC", PUBLIC_ROUTES), ("USER", USER_ROUTES),
                         ("RATE_LIMITED", RATE_LIMITED)):
        missing = listed - routes
        assert not missing, f"{name} : routes inexistantes {sorted(missing)}"


def test_surface_anonyme(client, all_features):
    leaks = []
    for method, path in _routes(client.app):
        if (method, path) in PUBLIC_ROUTES:
            continue
        r = _call(client, method, path)
        if r.status_code not in (401, 403):
            leaks.append(f"{method} {path} -> {r.status_code}")
    assert not leaks, "routes accessibles sans authentification : " + ", ".join(leaks)


def test_compte_client_sans_privilege(client, user_token, all_features):
    leaks = []
    for method, path in _routes(client.app):
        if (method, path) in USER_ROUTES:
            continue
        r = _call(client, method, path, user_token)
        # 401/403 : refus ; 404/422/503 : rien d'exploitable (ressource absente,
        # requête vide, fonction indisponible). Jamais de succès ni d'erreur serveur.
        if r.status_code < 400 or r.status_code >= 500 and r.status_code != 503:
            leaks.append(f"{method} {path} -> {r.status_code}")
    assert not leaks, "routes privilégiées accessibles à un client : " + ", ".join(leaks)


def _rate_limit_names(route) -> set[str]:
    names = set()

    def walk(dep):
        call = dep.call
        if call is not None and "rate_limit" in getattr(call, "__qualname__", ""):
            names.add(call.__qualname__)
        for sub in dep.dependencies:
            walk(sub)

    walk(route.dependant)
    return names


def _api_routes(app):
    """(méthode, chemin) -> route, y compris les routeurs inclus (FastAPI récent
    les garde dans des _IncludedRouter : on lit leurs contextes effectifs)."""
    out = {}

    def walk(routes):
        for route in routes:
            contexts = getattr(route, "effective_route_contexts", None)
            if contexts is not None:
                items = contexts() if callable(contexts) else contexts
                for ctx in items:
                    for method in (ctx.methods or set()) - {"HEAD"}:
                        out[(method, ctx.path)] = ctx
            elif getattr(route, "dependant", None) is not None:
                for method in (route.methods or set()) - {"HEAD"}:
                    out[(method, route.path)] = route
            elif hasattr(route, "routes"):
                walk(route.routes)

    walk(app.router.routes)
    return out


def test_limites_de_debit(client):
    by_key = _api_routes(client.app)
    missing = [f"{m} {p}" for m, p in sorted(RATE_LIMITED) if not _rate_limit_names(by_key[(m, p)])]
    assert not missing, "routes sans limite de débit : " + ", ".join(missing)


def test_limite_de_debit_effective_sur_le_rendu_de_page(client, user_token, monkeypatch):
    from app import ratelimit

    from app.services import sources

    monkeypatch.setattr(sources, "xeer_page_png", lambda page: b"\x89PNG")  # rendu instantané
    monkeypatch.setattr(config, "RATE_LIMIT_ENABLED", True)
    ratelimit.reset()
    codes = [client.get("/api/sources/xeer/pages/1.png", headers=user_token).status_code
             for _ in range(121)]
    assert 429 not in codes[:120] and codes[120] == 429
    ratelimit.reset()


# --------------------------------------------------------------------------
# Fichiers piégés
# --------------------------------------------------------------------------
def test_pdf_trop_de_pages_refuse(monkeypatch):
    from app.ingest import formats, pdf

    monkeypatch.setattr(config, "LAW_MAX_PDF_PAGES", 3)
    data = make_pdf([f"Article {i}. Texte fictif de test." for i in range(1, 5)])
    with pytest.raises(ValueError, match="LAW_MAX_PDF_PAGES"):
        pdf.extract_pages(data, allow_ocr=False)
    with pytest.raises(ValueError):
        formats.extract("code.pdf", data, allow_ocr=False)
    monkeypatch.setattr(config, "LAW_MAX_PDF_PAGES", 4)
    pages, _ = pdf.extract_pages(data, allow_ocr=False)
    assert len(pages) == 4


def test_page_geante_rendue_a_taille_bornee(monkeypatch):
    from PIL import Image

    from app.ingest import pdf

    monkeypatch.setattr(config, "PAGE_RENDER_MAX_PX", 1200)
    giant = make_pdf(["Page fictive"]).replace(b"/MediaBox [0 0 595 842]",
                                               b"/MediaBox [0 0 14400 14400]")
    png = pdf.render_page_png(giant, 1)
    import io

    w, h = Image.open(io.BytesIO(png)).size
    assert max(w, h) <= 1200
    # Une page normale garde son échelle (1,5).
    monkeypatch.setattr(config, "PAGE_RENDER_MAX_PX", 3000)
    w, h = Image.open(io.BytesIO(pdf.render_page_png(make_pdf(["A4"]), 1))).size
    assert abs(w - 595 * 1.5) <= 1 and abs(h - 842 * 1.5) <= 1


# --------------------------------------------------------------------------
# Journal d'export
# --------------------------------------------------------------------------
def test_journal_export_refuse_la_conversation_d_autrui(client, user_token):
    r = client.post("/api/chat/ask", headers=user_token, json={"question": "Waa maxay xeer?"})
    assert r.status_code == 200, r.text
    conv = r.json()["conversation_id"]
    ok = client.post("/api/audit-logs/events", headers=user_token,
                     json={"action": "export", "conversation_id": conv, "format": "pdf"})
    assert ok.status_code == 204
    other = client.post("/api/auth/register", json={"email": "autre@exemple.dj",
                                                     "password": "MotDePasseAutre2026",
                                                     "full_name": "Autre"}).json()["token"]
    h = {"Authorization": f"Bearer {other}"}
    r = client.post("/api/audit-logs/events", headers=h,
                    json={"action": "export", "conversation_id": conv, "format": "pdf"})
    assert r.status_code == 404
    r = client.post("/api/audit-logs/events", headers=h,
                    json={"action": "export", "analysis_id": 1, "format": "pdf"})
    assert r.status_code == 404
    # Export d'une consultation pas encore enregistrée : accepté, sans cible.
    r = client.post("/api/audit-logs/events", headers=h, json={"action": "export"})
    assert r.status_code == 204


# --------------------------------------------------------------------------
# Dépendances
# --------------------------------------------------------------------------
def _pins(path: Path) -> dict[str, str]:
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s;]+)$", line)
        if m:
            pins[m.group(1).lower().replace("_", "-")] = m.group(2)
    return pins


def test_versions_identiques_entre_fichiers_requirements():
    prod = _pins(ROOT / "requirements.txt")
    for name in ("requirements-dev.txt", "requirements-demo.txt", "requirements-scripts.txt"):
        other = _pins(ROOT / name)
        diff = {k: (prod[k], v) for k, v in other.items() if k in prod and prod[k] != v}
        assert not diff, f"{name} diverge de requirements.txt : {diff}"


def test_contraintes_entre_paquets_figes():
    """Un paquet figé ne doit pas exiger une autre version d'un paquet figé
    (ex. reportlab 5.1.3 exige pillow>=13 : pillow==12.3.0 rendait l'image
    impossible à construire). Vérifié sur les métadonnées des paquets installés."""
    from packaging.requirements import Requirement
    from packaging.version import Version

    pins = _pins(ROOT / "requirements.txt")
    conflicts, checked = [], 0
    for name, version in pins.items():
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        if dist.version != version:
            continue        # autre version installée localement : métadonnées non probantes
        for raw in dist.requires or []:
            req = Requirement(raw)
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue
            dep = req.name.lower().replace("_", "-")
            if dep in pins:
                checked += 1
                if not req.specifier.contains(Version(pins[dep]), prereleases=True):
                    conflicts.append(f"{name}=={version} exige {req} ; figé : {dep}=={pins[dep]}")
    assert not conflicts, "; ".join(conflicts)
    assert checked > 0
