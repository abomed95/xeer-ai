"""Garde-fous de mise en production (phase 13 : stabilisation).

- les routes utilisées par la PWA et l'APK avant la refonte existent toujours ;
- la chaîne de migrations est linéaire (une seule tête) ;
- toutes les nouvelles fonctions sont désactivées par défaut ;
- le script de vérification post-déploiement (app.ops.smoke) détecte les régressions
  et n'envoie que des requêtes sans effet.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.ops import smoke

ROOT = Path(__file__).resolve().parents[1]

# Routes de la branche main au moment de la refonte (relevé de l'OpenAPI de main).
# La PWA et l'APK (TWA) les appellent : elles ne doivent jamais disparaître.
LEGACY_ROUTES = {
    ("GET", "/api/admin/leads"), ("PUT", "/api/admin/leads/{lead_id}/status"),
    ("GET", "/api/admin/payments"), ("GET", "/api/admin/stats"), ("GET", "/api/admin/users"),
    ("PUT", "/api/admin/users/{user_id}/plan"),
    ("POST", "/api/auth/login"), ("GET", "/api/auth/me"), ("PUT", "/api/auth/password"),
    ("PUT", "/api/auth/profile"), ("POST", "/api/auth/register"),
    ("POST", "/api/billing/checkout"), ("POST", "/api/billing/confirm"),
    ("GET", "/api/billing/history"), ("POST", "/api/billing/org-lead"),
    ("GET", "/api/billing/plans"), ("POST", "/api/billing/webhook/{provider_id}"),
    ("POST", "/api/chat/ask"), ("GET", "/api/chat/conversations"),
    ("DELETE", "/api/chat/conversations/{conv_id}"), ("GET", "/api/chat/conversations/{conv_id}"),
    ("POST", "/api/chat/messages/{message_id}/feedback"),
    ("GET", "/api/health"), ("GET", "/api/health/ready"),
}

# Drapeaux des nouvelles fonctions : tous à « 0 » par défaut.
NEW_FLAGS = ("LAW_ENGINE_ENABLED", "LAW_LIBRARY_ENABLED", "REGULATORY_WATCH_ENABLED",
             "LLM_USAGE_ENABLED", "EMAIL_ENABLED")


def _routes(app) -> set[tuple[str, str]]:
    return {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops
            if m in ("get", "post", "put", "patch", "delete")}


def test_routes_historiques_toujours_presentes(client):
    missing = LEGACY_ROUTES - _routes(client.app)
    assert not missing, f"routes historiques supprimées : {sorted(missing)}"


def test_chaine_de_migrations_lineaire():
    revs = {}
    for f in sorted((ROOT / "app/migrations/versions").glob("[0-9]*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        vals = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Name)
                and t.id in ("revision", "down_revision") and isinstance(n.value, ast.Constant)}
        revs[vals["revision"]] = vals.get("down_revision")
    heads = set(revs) - set(revs.values())
    assert len(heads) == 1, f"plusieurs têtes : {heads}"
    roots = [r for r, d in revs.items() if d is None]
    assert roots == ["0001_baseline"]
    # Chaque révision pointe vers la précédente dans l'ordre des fichiers.
    ordered = sorted(revs)
    for prev, cur in zip(ordered, ordered[1:], strict=False):
        assert revs[cur] == prev, f"{cur} devrait suivre {prev}"


def test_nouvelles_fonctions_desactivees_par_defaut(tmp_path):
    env = {k: v for k, v in os.environ.items()
           if k not in NEW_FLAGS and not k.startswith(("LLM_PROVIDER_", "ORG_DOCS_"))}
    env["XEER_DATABASE_PATH"] = str(tmp_path / "flags.db")
    code = ("import json; from app import config; print(json.dumps({"
            + ", ".join(f"'{f}': config.{f}" for f in NEW_FLAGS)
            + ", 'xeer': config.LLM_PROVIDER_XEER, 'org_key': bool(config.ORG_DOCS_ENCRYPTION_KEY)"
            "}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True, check=True)
    flags = json.loads(out.stdout.strip().splitlines()[-1])
    assert all(flags[f] is False for f in NEW_FLAGS), flags
    assert flags["xeer"] == "current"       # le Xeer garde son appel OpenAI historique
    assert flags["org_key"] is False        # documents privés désactivés sans clé


# --------------------------------------------------------------------------
# Vérification post-déploiement
# --------------------------------------------------------------------------
def _fetch_from(client, override=None):
    sent = []

    def fetch(method, path, headers):
        sent.append((method, path, dict(headers)))
        if override and (method, path) in override:
            return smoke.Response(override[(method, path)], b"{}")
        r = client.request(method, path, headers=headers,
                           json={} if method == "POST" else None)
        return smoke.Response(r.status_code, r.content)

    return fetch, sent


def test_smoke_sur_la_revision_courante(client):
    fetch, sent = _fetch_from(client)
    rep = smoke.run(fetch, expect={"law": False, "regulatory_watch": False})
    assert rep.failures == 0, smoke.format_report(rep, "test")
    names = {c["name"] for c in rep.checks}
    assert "historique POST /api/chat/ask" in names and "page /sw.js" in names
    # Sans jeton : seulement des GET, ou des POST anonymes (qui doivent être refusés).
    assert all(m == "GET" or not h for m, _, h in sent)
    assert {p for m, p, _ in sent if m == "POST"} == {"/api/chat/ask", "/api/comparison/chat"}


def test_smoke_detecte_les_regressions(client):
    fetch, _ = _fetch_from(client, {("POST", "/api/chat/ask"): 404,
                                    ("GET", "/api/org"): 200,
                                    ("GET", "/api/watch/status"): 500})
    rep = smoke.run(fetch, expect={"law": True})
    failed = {c["name"] for c in rep.checks if c["level"] == "echec"}
    assert failed == {"historique POST /api/chat/ask", "nouvelle GET /api/org",
                      "nouvelle GET /api/watch/status", "attendu law=on"}


def test_smoke_authentifie_et_code_de_sortie(client, user_token, tmp_path, capsys):
    token = user_token["Authorization"].split(" ", 1)[1]
    fetch, sent = _fetch_from(client)
    out = tmp_path / "rapport.json"
    code = smoke.main(["--url", "http://test", "--token", token, "--expect", "law=off",
                       "--json", str(out)], fetch=fetch)
    assert code == 0
    assert "[OK  ] authentifié GET /api/auth/me" in capsys.readouterr().out
    # Le jeton ne sert qu'à des GET.
    assert all(m == "GET" for m, _, h in sent if h)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["url"] == "http://test" and data["checks"]
    assert token not in out.read_text(encoding="utf-8")

    fetch, _ = _fetch_from(client, {("GET", "/api/health"): 503})
    assert smoke.main(["--url", "http://test", "--wait", "0"], fetch=fetch) == 1


def test_smoke_attend_le_demarrage_a_froid(client):
    fetch, _ = _fetch_from(client)
    calls = {"n": 0}
    slept = []

    def cold(method, path, headers):
        if path == "/api/health" and calls["n"] < 2:
            calls["n"] += 1
            return smoke.Response(0, b"timeout")
        return fetch(method, path, headers)

    rep = smoke.run(cold, wait=60, sleep=slept.append)
    assert rep.failures == 0 and slept == [5.0, 5.0]
    # Sans attente, l'échec est immédiat.
    calls["n"] = 0
    assert smoke.run(cold, wait=0, sleep=slept.append).failures >= 1


def test_smoke_option_expect_invalide():
    assert smoke.parse_expect("law=on, workspaces=off") == {"law": True, "workspaces": False}
    for bad in ("law=yes", "inconnu=on", "law"):
        with pytest.raises(ValueError):
            smoke.parse_expect(bad)
    with pytest.raises(SystemExit):
        smoke.main(["--url", "http://x", "--expect", "law=1"], fetch=lambda *a: None)


def test_smoke_en_tete_supplementaire(monkeypatch):
    assert smoke.parse_headers(["X-Serverless-Authorization: Bearer a:b"]) == {
        "X-Serverless-Authorization": "Bearer a:b"}
    with pytest.raises(ValueError):
        smoke.parse_headers(["sans-deux-points"])
    seen = {}

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout):
        seen.update(req.headers)
        return _Resp()

    monkeypatch.setattr(smoke.urllib.request, "urlopen", fake_urlopen)
    smoke.http_fetch("http://x", extra_headers={"X-Serverless-Authorization": "Bearer t"})(
        "GET", "/api/health", {})
    assert seen.get("X-serverless-authorization") == "Bearer t"


def test_smoke_serveur_injoignable():
    rep = smoke.run(smoke.http_fetch("http://127.0.0.1:9", timeout=2))
    assert rep.failures > 0
    assert any("HTTP 0" in c["detail"] for c in rep.checks)
