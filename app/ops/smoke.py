"""Vérification post-déploiement d'une révision (staging ou production).

    python -m app.ops.smoke --url https://xeer-ai-staging-....run.app
    python -m app.ops.smoke --url "$URL" --expect law=on,library=off --json rapport.json
    python -m app.ops.smoke --url "$URL" --token "$JETON"     # + contrôles authentifiés

    # Staging privé (IAM Cloud Run) : jeton d'identité Google dans un en-tête à part.
    python -m app.ops.smoke --url "$URL" \
        --header "X-Serverless-Authorization: Bearer $(gcloud auth print-identity-token)"

Garanties : uniquement des requêtes GET, ou des POST SANS authentification qui doivent
être refusés (401). Aucune écriture en base, aucun appel LLM, aucun quota consommé.
Bibliothèque standard seulement (urllib) : utilisable depuis n'importe quel poste.

Ce que le script vérifie :
1. santé : /api/health (200) et /api/health/ready (200, sinon avertissement) ;
2. pages et PWA : /, /app.html, manifeste et service worker (200) ;
3. routes historiques de la PWA et de l'APK : présentes et protégées (401, jamais 404 ni 5xx) ;
4. routes des phases 3 à 12 : protégées (401/403), jamais 5xx ;
5. vue publique : structure attendue, et fonctions actives conformes à --expect ;
6. avec --token : /api/auth/me et /api/engines répondent 200.

Code de sortie : 0 si aucun échec (les avertissements n'échouent pas), 1 sinon.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Callable

# (méthode, chemin) : routes utilisées par la PWA et l'APK (TWA) avant la refonte.
# Elles doivent exister et refuser un appel anonyme.
LEGACY_PROTECTED = (
    ("POST", "/api/chat/ask"),
    ("GET", "/api/chat/conversations"),
    ("GET", "/api/auth/me"),
    ("GET", "/api/billing/history"),
    ("GET", "/api/admin/stats"),
)
LEGACY_PUBLIC = (("GET", "/api/billing/plans"),)
# Routes ajoutées par les phases 3 à 18 : protégées, quel que soit l'état des drapeaux.
NEW_PROTECTED = (
    ("POST", "/api/comparison/chat"),
    ("GET", "/api/library/status"),
    ("GET", "/api/library/campaigns"),
    ("GET", "/api/org"),
    ("GET", "/api/org/drafts"),
    ("GET", "/api/workspaces"),
    ("GET", "/api/watch/status"),
    ("GET", "/api/audit-logs"),
    ("GET", "/api/admin/llm-usage"),          # phase 16
    ("GET", "/api/org/usage"),                # phase 16
    ("GET", "/api/admin/email"),              # phase 18
)
PAGES = ("/", "/app.html", "/library.html", "/org.html", "/watch.html",
         "/manifest.webmanifest", "/sw.js")
# Noms acceptés par --expect -> chemin dans la vue publique.
EXPECTABLE = {
    "law": ("law", "available"),
    "comparison": ("comparison", "available"),
    "org_documents": ("features", "org_documents"),
    "contract_analysis": ("features", "contract_analysis"),
    "document_generation": ("features", "document_generation"),
    "workspaces": ("features", "workspaces"),
    "regulatory_watch": ("features", "regulatory_watch"),
}


@dataclass
class Response:
    status: int
    body: bytes = b""

    def json(self):
        return json.loads(self.body.decode("utf-8"))


Fetch = Callable[[str, str, dict], Response]


@dataclass
class Report:
    checks: list[dict] = field(default_factory=list)

    def add(self, name: str, level: str, detail: str = "") -> None:
        self.checks.append({"name": name, "level": level, "detail": detail})

    @property
    def failures(self) -> int:
        return sum(1 for c in self.checks if c["level"] == "echec")

    @property
    def warnings(self) -> int:
        return sum(1 for c in self.checks if c["level"] == "alerte")


def http_fetch(base_url: str, timeout: float = 30, extra_headers: dict | None = None) -> Fetch:
    """Requêtes HTTP réelles. extra_headers (ex. accès IAM au staging) part sur chaque requête
    et n'apparaît jamais dans le rapport."""
    base = base_url.rstrip("/")
    extra = dict(extra_headers or {})

    def fetch(method: str, path: str, headers: dict) -> Response:
        data = b"{}" if method == "POST" else None
        hdrs = {"User-Agent": "xeer-smoke-check", "Accept": "application/json, */*",
                **extra, **headers}
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — URL fournie
                return Response(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return Response(exc.code, exc.read() or b"")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return Response(0, str(exc).encode())

    return fetch


def parse_headers(raw: list[str] | None) -> dict[str, str]:
    out = {}
    for item in raw or []:
        name, sep, value = item.partition(":")
        if not sep or not name.strip() or not value.strip():
            raise ValueError("--header : format « Nom: valeur » attendu")
        out[name.strip()] = value.strip()
    return out


def parse_expect(raw: str | None) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for part in filter(None, (p.strip() for p in (raw or "").split(","))):
        name, _, value = part.partition("=")
        if name not in EXPECTABLE or value not in ("on", "off"):
            raise ValueError(f"--expect : « {part} » invalide (noms : {', '.join(EXPECTABLE)} ; "
                             "valeurs : on/off)")
        out[name] = value == "on"
    return out


def run(fetch: Fetch, *, token: str | None = None, expect: dict[str, bool] | None = None,
        wait: float = 0, sleep: Callable[[float], None] = time.sleep) -> Report:
    rep = Report()

    # 1. Santé. Démarrage à froid de Cloud Run : on réessaie pendant `wait` secondes.
    r = fetch("GET", "/api/health", {})
    waited = 0.0
    while r.status in (0, 502, 503, 504) and waited < wait:
        step = min(5.0, wait - waited)
        sleep(step)
        waited += step
        r = fetch("GET", "/api/health", {})
    if r.status != 200:
        rep.add("santé /api/health", "echec", f"HTTP {r.status}")
    else:
        h = r.json()
        rep.add("santé /api/health", "ok", f"version {h.get('version')}, base {h.get('database')}")
        if h.get("demo_mode"):
            rep.add("mode démo", "alerte", "demo_mode actif : pas de vraie IA sur cette révision")
        if not h.get("persistent_storage"):
            rep.add("stockage persistant", "alerte", "base non PostgreSQL : données non durables")
    r = fetch("GET", "/api/health/ready", {})
    rep.add("disponibilité /api/health/ready", "ok" if r.status == 200 else "alerte",
            f"HTTP {r.status}" + ("" if r.status == 200 else " (instance pas encore prête ?)"))

    # 2. Pages et PWA
    for path in PAGES:
        r = fetch("GET", path, {})
        rep.add(f"page {path}", "ok" if r.status == 200 else "echec", f"HTTP {r.status}")

    # 3 et 4. Routes protégées
    def protected(method: str, path: str, legacy: bool) -> None:
        r = fetch(method, path, {})
        label = f"{'historique' if legacy else 'nouvelle'} {method} {path}"
        if r.status in (401, 403):
            rep.add(label, "ok", f"refus anonyme HTTP {r.status}")
        elif r.status == 404 and legacy:
            rep.add(label, "echec", "route absente : la PWA et l'APK casseraient")
        elif r.status == 200:
            rep.add(label, "echec", "accessible sans authentification")
        elif r.status == 0 or r.status >= 500:
            rep.add(label, "echec", f"HTTP {r.status}")
        else:
            rep.add(label, "alerte", f"HTTP {r.status} inattendu")

    for method, path in LEGACY_PROTECTED:
        protected(method, path, True)
    for method, path in NEW_PROTECTED:
        protected(method, path, False)
    for method, path in LEGACY_PUBLIC:
        r = fetch(method, path, {})
        rep.add(f"historique {method} {path}", "ok" if r.status == 200 else "echec",
                f"HTTP {r.status}")

    # 5. Vue publique et fonctions actives
    r = fetch("GET", "/api/public/overview", {})
    if r.status != 200:
        rep.add("vue publique /api/public/overview", "echec", f"HTTP {r.status}")
    else:
        ov = r.json()
        missing = {"xeer", "law", "comparison", "features", "plans"} - set(ov)
        rep.add("vue publique /api/public/overview", "echec" if missing else "ok",
                f"clés absentes : {sorted(missing)}" if missing else "structure conforme")
        if not missing:
            if not (ov["xeer"] or {}).get("available"):
                rep.add("moteur Xeer", "echec", "indisponible dans la vue publique")
            active = {n: bool((ov.get(a) or {}).get(b)) for n, (a, b) in EXPECTABLE.items()}
            rep.add("fonctions actives", "info",
                    ", ".join(f"{n}={'on' if v else 'off'}" for n, v in active.items()))
            for name, wanted in (expect or {}).items():
                got = active[name]
                rep.add(f"attendu {name}={'on' if wanted else 'off'}",
                        "ok" if got == wanted else "echec",
                        "" if got == wanted else f"constaté {'on' if got else 'off'}")

    # 6. Contrôles authentifiés (lecture seule)
    if token:
        auth = {"Authorization": f"Bearer {token}"}
        for path in ("/api/auth/me", "/api/engines"):
            r = fetch("GET", path, auth)
            rep.add(f"authentifié GET {path}", "ok" if r.status == 200 else "echec",
                    f"HTTP {r.status}")
    return rep


SYMBOL = {"ok": "OK  ", "info": "INFO", "alerte": "WARN", "echec": "FAIL"}


def format_report(rep: Report, url: str) -> str:
    lines = [f"Vérification post-déploiement : {url}", ""]
    lines += [f"[{SYMBOL[c['level']]}] {c['name']}" + (f" : {c['detail']}" if c["detail"] else "")
              for c in rep.checks]
    lines += ["", f"{rep.failures} échec(s), {rep.warnings} avertissement(s)."]
    return "\n".join(lines)


def main(argv: list[str] | None = None, fetch: Fetch | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", required=True, help="URL de la révision à vérifier")
    parser.add_argument("--token", help="jeton d'un compte de test (contrôles en lecture seule)")
    parser.add_argument("--expect", help="ex. law=on,regulatory_watch=off")
    parser.add_argument("--header", action="append",
                        help="en-tête ajouté à chaque requête (répétable), ex. accès IAM")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--wait", type=float, default=60,
                        help="secondes d'attente du démarrage à froid (défaut 60)")
    parser.add_argument("--json", help="écrit le rapport JSON dans ce fichier")
    args = parser.parse_args(argv)
    try:
        expect = parse_expect(args.expect)
        headers = parse_headers(args.header)
    except ValueError as exc:
        parser.error(str(exc))
    rep = run(fetch or http_fetch(args.url, args.timeout, headers), token=args.token,
              expect=expect, wait=args.wait)
    print(format_report(rep, args.url))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"url": args.url, **asdict(rep)}, fh, ensure_ascii=False, indent=2)
    return 1 if rep.failures else 0


if __name__ == "__main__":
    sys.exit(main())
