"""Phase 12 : élargissement du corpus domaine par domaine, chacun avec son jeu d'évaluation.

Corpus 100 % fictif (tests/law_fakes.py). Aucun texte de loi réel n'est créé ici.
"""
import json

import pytest

from app import config, database, workspaces
from app.corpus import campaigns, evaluate
from app.corpus.campaigns import CAMPAIGNS
from tests.law_fakes import FakeEmbedder
from tests.test_law_engine import ROOT, _engine, _ingest, law_db  # noqa: F401  (fixture)

pg = pytest.mark.skipif(not database.IS_POSTGRES, reason="PostgreSQL + pgvector requis")


# --------------------------------------------------------------------------
# Définitions et jeux d'évaluation (sans base)
# --------------------------------------------------------------------------
def test_campagnes_du_backlog_et_vocabulaire_ferme():
    assert [c.code for c in CAMPAIGNS] == ["commercial", "fiscal", "douanier", "bancaire",
                                          "penal", "procedure_civile", "marches_publics"]
    for c in CAMPAIGNS:
        for d in c.domains:
            assert d in workspaces.LEGAL_DOMAINS, d
    # Une campagne par domaine au plus : un texte compte dans une seule campagne.
    all_domains = [d for c in CAMPAIGNS for d in c.domains]
    assert len(all_domains) == len(set(all_domains))
    assert "Banque Centrale" in campaigns.get("bancaire").scope
    assert workspaces.canonical_domain("Marches  publics") == "marchés publics"
    assert campaigns.for_domain("MARCHÉS PUBLICS").code == "marches_publics"
    assert campaigns.for_domain("travail") is None and campaigns.for_domain("") is None
    with pytest.raises(campaigns.CampaignError):
        campaigns.get("ohada")


@pytest.mark.parametrize("code", [c.code for c in CAMPAIGNS])
def test_jeu_d_evaluation_par_domaine(code):
    items, sha = campaigns.load_eval(code)
    assert len(sha) == 64 and len(items) >= 8
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids)) and all(i.startswith(f"{code}-") for i in ids)
    for item in items:
        assert item["status"] in ("a_valider", "valide")
        # Moteur Droit : pas de somali (réorientation testée dans le jeu général).
        assert item["language"] in ("fr", "en", "ar") and not item["expect_somali_redirect"]
        assert item["question"].strip()
        # Rien d'inventé : sans validation par un juriste, ni article ni réponse.
        if item["status"] == "a_valider":
            assert not item["expected_articles"] and item["expected_answer"] is None
        if item["expect_refusal"]:
            assert item["expected_articles"] == []
    assert sum(i["expect_refusal"] for i in items) >= 2
    assert {i["language"] for i in items} - {"fr"}, "au moins une question en anglais ou arabe"


def test_ohada_jamais_attendu_comme_reponse():
    items, _ = campaigns.load_eval("commercial")
    ohada = [i for i in items if "OHADA" in i["question"]]
    assert ohada and all(i["expect_refusal"] for i in ohada)


def test_refus_du_jeu_pilote_rattaches_a_leur_domaine():
    lines = (ROOT / "tests/eval/law_eval.jsonl").read_text(encoding="utf-8").splitlines()
    items = {i["id"]: i for i in map(json.loads, lines)}
    assert items["law-008"]["domain"] == "pénal"
    assert items["law-009"]["domain"] == "commercial"
    assert campaigns.obsolete_refusals(list(items.values()), {"Pénal"}) == ["law-008"]
    assert campaigns.obsolete_refusals(list(items.values()), set()) == []


# --------------------------------------------------------------------------
# Critères de préparation (calcul pur)
# --------------------------------------------------------------------------
STATS_OK = {"questions": 10, "validated": 10, "validated_refusals": 2,
            "validated_with_articles": 8}
COV = {"published_documents": 2, "corpus_fingerprint": "abc"}
GOOD = {"recall_at_5": 0.9, "correct_refusal_rate": 1.0, "false_refusal_rate": 0.0,
        "domain_precision": 0.95}


def _run(**kw):
    return {"only_validated": True, "eval_sha256": "sha", "k": 5,
            "corpus": {"fingerprint": "abc"}, "metrics": dict(GOOD), **kw}


def _state(coverage=COV, stats=STATS_OK, last_run=None):
    return campaigns.readiness(coverage=coverage, stats=stats, eval_sha256="sha",
                               last_run=last_run)


def test_etats_de_preparation():
    empty = _state(coverage={"published_documents": 0}, last_run=_run())
    assert empty["state"] == "a_constituer"
    few = _state(stats={**STATS_OK, "validated": 3, "validated_refusals": 0})
    assert few["state"] == "jeu_a_valider" and len(few["missing"]) == 2
    assert _state()["state"] == "a_evaluer"
    assert _state(last_run=_run(only_validated=False))["state"] == "a_evaluer"
    assert _state(last_run=_run(eval_sha256="autre"))["state"] == "a_evaluer"
    changed = _state(last_run=_run(corpus={"fingerprint": "nouveau"}))
    assert changed["state"] == "a_evaluer" and "corpus" in changed["missing"][0]
    low = _state(last_run=_run(metrics={**GOOD, "recall_at_5": 0.5, "domain_precision": None}))
    assert low["state"] == "a_ameliorer"
    assert any("rappel@5 : 50%" in m for m in low["missing"])
    assert any("non mesuré" in m for m in low["missing"])
    ready = _state(last_run=_run())
    assert ready["state"] == "prete" and ready["missing"] == []


def test_seuils_configurables(monkeypatch):
    monkeypatch.setattr(config, "LAW_CAMPAIGN_MIN_RECALL", 0.95)
    assert _state(last_run=_run())["state"] == "a_ameliorer"


# --------------------------------------------------------------------------
# Accès
# --------------------------------------------------------------------------
def test_routes_reservees_a_la_bibliotheque(client, user_token, admin_token, monkeypatch):
    assert client.get("/api/library/campaigns").status_code == 401
    assert client.get("/api/library/campaigns", headers=admin_token).status_code == 503
    monkeypatch.setattr(config, "LAW_LIBRARY_ENABLED", True)
    assert client.get("/api/library/campaigns", headers=user_token).status_code == 403
    if not database.IS_POSTGRES:
        assert client.get("/api/library/campaigns", headers=admin_token).status_code == 503


def test_cli_exige_un_auteur_pour_enregistrer():
    with pytest.raises(SystemExit):
        evaluate.main(["--file", "x.jsonl", "--record"])


# --------------------------------------------------------------------------
# PostgreSQL : couverture, plan de corpus, évaluations
# --------------------------------------------------------------------------
@pytest.fixture
def corpus_db(law_db, client, monkeypatch):
    monkeypatch.setattr(config, "LAW_LIBRARY_ENABLED", True)
    with database.get_db() as db:
        db.execute("DELETE FROM legal_corpus_targets")
        db.execute("DELETE FROM legal_domain_eval_runs")
    yield client
    with database.get_db() as db:
        db.execute("DELETE FROM legal_corpus_targets")
        db.execute("DELETE FROM legal_domain_eval_runs")


def _set_domain(document_id, domain):
    with database.get_db() as db:
        db.execute("UPDATE legal_documents SET domain = ? WHERE document_id = ?",
                   (domain, document_id))


@pg
class TestCampagnes:
    def test_couverture_lue_dans_la_base(self, corpus_db, admin_token):
        from app.corpus import service

        _ingest(FakeEmbedder())                                    # publié
        _ingest(FakeEmbedder(), document_id="brouillon", publish=False, checksum="b" * 64)
        _set_domain("code-fictif", "Fiscal")
        _set_domain("brouillon", "fiscal")
        cov = service.coverage("fiscal")
        assert cov["published_documents"] == 1 and cov["in_progress_documents"] == 1
        assert cov["published_articles"] > 0 and cov["corpus_fingerprint"]
        assert {d["document_id"] for d in cov["documents"]} == {"code-fictif", "brouillon"}
        assert service.coverage("penal")["published_documents"] == 0
        r = corpus_db.get("/api/library/campaigns", headers=admin_token)
        assert r.status_code == 200
        data = r.json()
        fiscal = next(c for c in data["campaigns"] if c["code"] == "fiscal")
        assert fiscal["readiness"]["state"] == "jeu_a_valider"
        assert fiscal["evaluation"]["questions"] >= 8 and fiscal["evaluation"]["validated"] == 0
        assert data["unclassified"] == {"published_without_domain": 0,
                                        "published_outside_campaigns": 0}
        _set_domain("code-fictif", None)
        data = corpus_db.get("/api/library/campaigns", headers=admin_token).json()
        assert data["unclassified"]["published_without_domain"] == 1

    def test_plan_de_corpus(self, corpus_db, admin_token):
        stored = _ingest(FakeEmbedder())
        with database.get_db() as db:
            pk = db.execute("SELECT id FROM legal_documents WHERE document_id = 'code-fictif'"
                            ).fetchone()["id"]
        url = "/api/library/campaigns/fiscal/targets"
        assert corpus_db.post(url, headers=admin_token, json={"title": " "}).status_code in (400,
                                                                                           422)
        assert corpus_db.post("/api/library/campaigns/ohada/targets", headers=admin_token,
                              json={"title": "x"}).status_code == 404
        assert corpus_db.post(url, headers=admin_token,
                              json={"title": "Texte fictif", "document_pk": 999999}
                              ).status_code == 400
        r = corpus_db.post(url, headers=admin_token, json={
            "title": "Texte fictif à réunir", "notes": "demandé au service juridique"})
        assert r.status_code == 201, r.text
        target = r.json()
        assert target["status"] == "wanted" and target["official_reference"] is None
        assert target["published"] is False
        r = corpus_db.patch(f"/api/library/targets/{target['id']}", headers=admin_token,
                            json={"status": "obtained", "document_pk": pk})
        assert r.status_code == 200 and r.json()["published"] is True
        assert r.json()["document_slug"] == "code-fictif"
        assert corpus_db.patch(f"/api/library/targets/{target['id']}", headers=admin_token,
                               json={"status": "inconnu"}).status_code == 422
        summary = corpus_db.get("/api/library/campaigns/fiscal", headers=admin_token).json()
        assert summary["targets_summary"]["obtained"] == 1
        assert summary["targets_summary"]["published"] == 1
        with database.get_db() as db:
            logs = db.execute("SELECT details FROM audit_logs WHERE action = "
                              "'corpus_target_change' ORDER BY id").fetchall()
        assert [json.loads(r["details"])["op"] for r in logs][-2:] == ["create", "update"]
        assert corpus_db.delete(f"/api/library/targets/{target['id']}",
                                headers=admin_token).status_code == 200
        assert corpus_db.delete(f"/api/library/targets/{target['id']}",
                                headers=admin_token).status_code == 404
        assert stored["version_id"]

    def test_evaluation_enregistree_jusqu_a_prete(self, corpus_db, admin_token, tmp_path,
                                                 monkeypatch):
        from app.corpus import service

        _ingest(FakeEmbedder())
        _set_domain("code-fictif", "fiscal")
        items = [
            {"id": "fiscal-001", "status": "valide", "language": "fr",
             "question": "Combien de jours de congé annuel payé ?",
             "expected_articles": [{"document_id": "code-fictif", "article_number": "2"}],
             "expected_answer": None, "expect_refusal": False, "expect_somali_redirect": False},
            {"id": "fiscal-002", "status": "valide", "language": "fr",
             "question": "Procédure de divorce par consentement mutuel ?",
             "expected_articles": [], "expected_answer": None, "expect_refusal": True,
             "expect_somali_redirect": False},
        ]
        (tmp_path / "fiscal.jsonl").write_text(
            "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
        monkeypatch.setattr(campaigns, "EVALS_DIR", tmp_path)
        monkeypatch.setattr(config, "LAW_CAMPAIGN_MIN_VALIDATED", 2)
        monkeypatch.setattr(config, "LAW_CAMPAIGN_MIN_REFUSALS", 1)

        before = service.campaign("fiscal")["readiness"]
        assert before["state"] == "a_evaluer"
        with pytest.raises(campaigns.CampaignError):
            evaluate.run_campaign("fiscal", k=5, generate=False, only_validated=True,
                                  record=True, actor=None, engine=_engine("ok"))
        report = evaluate.run_campaign("fiscal", k=5, generate=False, only_validated=True,
                                       record=True, actor="editeur@x.example.com",
                                       engine=_engine("ok"))
        assert report["recall_at_5"] == 1.0 and report["correct_refusal_rate"] == 1.0
        assert report["domain_precision"] == 1.0
        assert report["recorded"]["corpus"]["published_documents"] == 1
        summary = corpus_db.get("/api/library/campaigns/fiscal", headers=admin_token).json()
        assert summary["readiness"]["state"] == "prete", summary["readiness"]
        runs = corpus_db.get("/api/library/campaigns/fiscal/evaluations",
                             headers=admin_token).json()["runs"]
        assert len(runs) == 1 and runs[0]["created_by"] == "editeur@x.example.com"
        assert runs[0]["details"][0]["id"] == "fiscal-001"

        # Le corpus change (nouveau texte publié dans le domaine) : à réévaluer.
        _ingest(FakeEmbedder(), document_id="autre", title="Autre code fictif",
                checksum="c" * 64)
        _set_domain("autre", "fiscal")
        assert service.campaign("fiscal")["readiness"]["state"] == "a_evaluer"

    def test_precision_de_domaine_et_refus_caducs(self, corpus_db):
        _ingest(FakeEmbedder())
        _set_domain("code-fictif", "travail")
        items = [
            {"id": "q", "status": "valide", "question": "Combien de jours de congé annuel payé ?",
             "expected_articles": None, "expect_refusal": False},
            {"id": "r", "status": "valide", "question": "Combien de jours de congé annuel ?",
             "expected_articles": [], "expect_refusal": True, "domain": "travail"},
        ]
        from app.corpus import service

        report = evaluate.evaluate(items, 5, False, _engine("ok"),
                                   campaign=campaigns.get("fiscal"),
                                   covered_domains=service.covered_domains())
        # Passages d'un texte « travail » pour une campagne fiscale : hors domaine.
        assert report["domain_precision"] == 0.0
        assert report["obsolete_refusals"] == ["r"]
        assert report["correct_refusal_rate"] is None
        _set_domain("code-fictif", None)       # sans domaine : toujours inclus
        report = evaluate.evaluate(items[:1], 5, False, _engine("ok"),
                                   campaign=campaigns.get("fiscal"))
        assert report["domain_precision"] == 1.0


# --------------------------------------------------------------------------
# Suggestion d'articles (aide à la validation, lecture seule)
# --------------------------------------------------------------------------
def test_suggest_s_utilise_seul():
    for argv in (["--campaign", "fiscal", "--suggest", "--record"],
                 ["--campaign", "fiscal", "--suggest", "--generate"],
                 ["--all", "--suggest"]):
        with pytest.raises(SystemExit):
            evaluate.main(argv)


@pg
class TestSuggestion:
    def test_candidats_sans_ecrire_dans_le_jeu(self, corpus_db, tmp_path, monkeypatch, capsys):
        _ingest(FakeEmbedder())
        _set_domain("code-fictif", "fiscal")
        items = [
            {"id": "fiscal-001", "status": "a_valider", "language": "fr",
             "question": "Combien de jours de congé annuel payé ?", "expected_articles": None,
             "expected_answer": None, "expect_refusal": False, "expect_somali_redirect": False},
            {"id": "fiscal-002", "status": "a_valider", "language": "fr",
             "question": "Combien de jours de congé annuel payé, encore ?",
             "expected_articles": [], "expected_answer": None, "expect_refusal": True,
             "expect_somali_redirect": False},
        ]
        path = tmp_path / "fiscal.jsonl"
        raw = "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items)
        path.write_text(raw, encoding="utf-8")
        monkeypatch.setattr(campaigns, "EVALS_DIR", tmp_path)
        from app.rag import embeddings

        embeddings.set_embedder(FakeEmbedder())
        try:
            out_json = tmp_path / "suggestions.json"
            assert evaluate.main(["--campaign", "fiscal", "--suggest", "--json",
                                  str(out_json)]) == 0
        finally:
            embeddings.set_embedder(None)
        text = capsys.readouterr().out
        assert "à CONFIRMER" in text and "[fiscal-001]" in text
        assert '{"document_id": "code-fictif", "article_number": "2"}' in text
        assert "ATTENTION : refus attendu" in text
        entries = json.loads(out_json.read_text(encoding="utf-8"))
        first = entries[0]["candidates"]
        assert first and first[0]["document_id"] == "code-fictif"
        assert {"excerpt", "score", "below_threshold", "legal_status"} <= set(first[0])
        assert len({(c["document_id"], c["article_number"]) for c in first}) == len(first)
        # Lecture seule : le jeu d'évaluation n'est pas modifié.
        assert path.read_text(encoding="utf-8") == raw

    def test_filtre_de_domaine_et_identifiants(self, corpus_db):
        _ingest(FakeEmbedder())
        _set_domain("code-fictif", "travail")
        item = {"id": "x", "status": "a_valider",
                "question": "Combien de jours de congé annuel payé ?"}
        engine = _engine("ok")
        fiscal = campaigns.get("fiscal")
        assert evaluate.suggest([item], 5, engine, campaign=fiscal)[0]["candidates"] == []
        found = evaluate.suggest([item], 5, engine, campaign=fiscal, domain_filter=False)
        assert found[0]["candidates"][0]["domain"] == "travail"
        so = evaluate.suggest([{"id": "s", "status": "a_valider",
                                "question": "Waa maxay xuquuqda shaqaalaha ee sharciga?"}], 5,
                              engine)
        assert so[0]["candidates"] == [] and "somali" in so[0]["note"]
        with pytest.raises(SystemExit):
            evaluate.main(["--campaign", "fiscal", "--suggest", "--ids", "inexistant"])
