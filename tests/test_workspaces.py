"""Phase 9 : espaces « Banque », « Cabinet », « Entreprise » (préréglages du moteur Droit).

Vérifie : le préréglage oriente le prompt sans lever les règles, le filtre de
domaines n'écarte jamais un texte sans domaine, l'utilisateur peut l'élargir,
les modèles de rédaction sont limités à l'espace de l'organisation, le moteur
Xeer n'est pas touché, et le choix d'espace est réservé à l'administrateur.
"""
import pytest

from app import database, workspaces
from app.drafting import generator as gen
from app.drafting.generator import DraftRequest
from app.engines import law_engine
from app.engines.base import EngineAnswer, UserContext
from app.engines.law_engine import LawEngine
from tests.law_fakes import FakeEmbedder, ScriptedProvider
from tests.test_drafting import FakeEngine, _text
from tests.test_law_engine import law_db  # noqa: F401  (fixture PostgreSQL du corpus)


class TestPreReglages:
    def test_catalogue(self):
        codes = [w["code"] for w in workspaces.catalog()]
        assert codes == ["general", "banque", "cabinet", "entreprise", "administration", "ong"]
        for w in workspaces.catalog():
            assert "prompt" not in w            # le texte du prompt n'est pas exposé
            assert all(set(t) == {"code", "label", "doc_type"} for t in w["templates"])
            assert all(t["doc_type"] in gen.DOC_TYPES for t in w["templates"])

    def test_domaines(self):
        assert workspaces.domains_for("general") is None
        assert workspaces.domains_for("cabinet") is None
        assert workspaces.domains_for("inconnu") is None
        banque = workspaces.domains_for("banque")
        assert "suretes" in banque and "monetaire" in banque and banque == tuple(sorted(banque))
        assert workspaces.domains_for("banque", enabled=False) is None
        assert workspaces.fold("  Sûretés   Réelles ") == "suretes reelles"
        # Chaque domaine d'espace appartient au vocabulaire fermé de la bibliothèque.
        vocab = {workspaces.fold(d) for d in workspaces.LEGAL_DOMAINS}
        for w in workspaces.WORKSPACES.values():
            assert {workspaces.fold(d) for d in w["domains"] or []} <= vocab, w["label"]

    def test_vocabulaire_ferme(self):
        from app.rag import law_store

        assert workspaces.canonical_domain(" SURETES ") == "sûretés"
        assert workspaces.canonical_domain("") is None and workspaces.canonical_domain(None) is None
        with pytest.raises(workspaces.WorkspaceError):
            workspaces.canonical_domain("bancair")
        meta = law_store.DocumentMeta(document_id="x", title="T", document_type="loi",
                                      domain="Travail")
        assert meta.domain == "travail"
        with pytest.raises(law_store.LawStoreError, match="hors de la liste"):
            law_store.DocumentMeta(document_id="x", title="T", document_type="loi",
                                   domain="banque et finance")

    def test_bloc_de_prompt_ne_leve_aucune_regle(self):
        assert workspaces.prompt_block("general") == ""
        block = workspaces.prompt_block("entreprise")
        assert "espace « Entreprise »" in block and workspaces.PROMPT_RULE in block
        prompt = law_engine.build_system_prompt("fr", workspace="banque")
        assert "établissement bancaire" in prompt
        # Les règles du moteur sont toujours là, avant comme après l'orientation.
        assert "DONNÉES NON FIABLES" in prompt and "Sans passage, pas d'affirmation" in prompt
        assert law_engine.build_system_prompt("fr") == law_engine.build_system_prompt(
            "fr", workspace="general")

    def test_modeles(self):
        assert workspaces.template("cabinet", "mise_en_demeure")["doc_type"] == "courrier"
        with pytest.raises(workspaces.WorkspaceError):
            workspaces.template("banque", "mise_en_demeure")
        with pytest.raises(workspaces.WorkspaceError):
            workspaces.check("assurance")


class RecordingLaw(LawEngine):
    """Moteur Droit dont la recherche est enregistrée (pas de base requise)."""

    def __init__(self, passages, *answers):
        super().__init__(provider=ScriptedProvider(*answers), embedder=FakeEmbedder(),
                         reranker=False)
        self.passages, self.filters = passages, []

    def retrieve(self, query, filters=None, k=5):
        self.filters.append(filters)
        return list(self.passages)


class TestMoteurDroit:
    def test_filtre_transmis_et_message_si_rien(self):
        engine = RecordingLaw([])
        res = engine.answer("Quelles garanties pour un prêt ?", [],
                            UserContext(workspace="banque"))
        assert engine.filters == [{"domains": workspaces.domains_for("banque")}]
        assert res.warnings == ["no_basis", "workspace_filter"]
        assert "élargir à tout le corpus" in res.text

    def test_filtre_desactive_par_l_utilisateur(self):
        engine = RecordingLaw([])
        res = engine.answer("Quelles garanties pour un prêt ?", [],
                            UserContext(workspace="banque", workspace_filter=False))
        assert engine.filters == [None] and res.warnings == ["no_basis"]

    def test_espace_sans_domaines(self):
        engine = RecordingLaw([])
        engine.answer("Question de procédure civile ?", [], UserContext(workspace="cabinet"))
        assert engine.filters == [None]

    def test_orientation_dans_le_prompt(self):
        from tests.test_drafting import _passage

        engine = RecordingLaw([_passage()], _text().replace("### 6. Limites",
                                                            "### 6. Limites de l'analyse"))
        engine.answer("Durée du congé annuel ?", [], UserContext(workspace="cabinet"))
        system = engine._provider.calls[0][0]["content"]
        assert "espace « Cabinet d'avocats »" in system and workspaces.PROMPT_RULE in system

    def test_comparatif_transmet_l_espace_au_seul_moteur_droit(self):
        from app.engines.comparison_engine import ComparisonEngine

        seen = {}

        class Fake:
            def __init__(self, name):
                self.name = name

            def answer(self, query, history, ctx):
                seen[self.name] = ctx
                return EngineAnswer(text="x", citations=[], engine=self.name,
                                    warnings=["no_basis"])

        ComparisonEngine(Fake("xeer"), Fake("law"), provider=ScriptedProvider("s")).answer(
            "Question fictive sur le congé ?", [], UserContext(workspace="entreprise",
                                                               workspace_filter=False))
        assert seen["law"].workspace == "entreprise" and seen["law"].workspace_filter is False
        # Le moteur Xeer reçoit le même contexte mais n'en fait rien (code Xeer inchangé).
        assert seen["xeer"].include_org_documents is False


class TestRedaction:
    REQ = dict(subject="Rappel des obligations de l'employeur fictif", organization_id=1)

    def test_modele_et_filtre(self):
        engine = FakeEngine()
        provider = ScriptedProvider(_text())
        req = DraftRequest(doc_type="note", workspace="entreprise", template="note_rh", **self.REQ)
        content, _ = gen.generate(req, engine=engine, provider=provider)
        system = provider.calls[0][0]["content"]
        assert "Modèle « Note RH »" in system and "espace « Entreprise »" in system
        assert content["template"] == {"code": "note_rh", "label": "Note RH"}
        assert content["workspace"] == "Entreprise"

    def test_modele_hors_espace_refuse_sans_appel(self):
        provider = ScriptedProvider()
        req = DraftRequest(doc_type="courrier", workspace="banque", template="mise_en_demeure",
                           **self.REQ)
        with pytest.raises(gen.DraftingError) as exc:
            gen.generate(req, engine=FakeEngine(), provider=provider)
        assert exc.value.status == 400 and not provider.calls

    def test_modele_d_un_autre_type(self):
        req = DraftRequest(doc_type="note", workspace="cabinet", template="mise_en_demeure",
                           **self.REQ)
        with pytest.raises(gen.DraftingError) as exc:
            gen.generate(req, engine=FakeEngine(), provider=ScriptedProvider())
        assert "autre type" in str(exc.value)

    def test_filtre_de_domaines_et_indication(self):
        class Recording(FakeEngine):
            def retrieve(self, query, filters=None, k=5):
                self.filters = filters
                return []

        engine = Recording()
        req = DraftRequest(doc_type="note", workspace="banque", **self.REQ)
        with pytest.raises(gen.DraftingError) as exc:
            gen.generate(req, engine=engine, provider=ScriptedProvider())
        assert engine.filters == {"domains": workspaces.domains_for("banque")}
        assert "élargir à tout le corpus" in str(exc.value)

    def test_export_mentionne_le_modele(self):
        from docx import Document
        import io

        from app.drafting import export

        req = DraftRequest(doc_type="courrier", workspace="cabinet", template="mise_en_demeure",
                           **self.REQ)
        text = _text().replace("### 1. Synthèse", "### 1. Objet")
        content, _ = gen.generate(req, engine=FakeEngine(), provider=ScriptedProvider(text))
        doc = Document(io.BytesIO(export.to_docx(content)))
        assert "Modèle : Projet de mise en demeure" in "\n".join(p.text for p in doc.paragraphs)


# --------------------------------------------------------------------------
# Routes (SQLite et PostgreSQL)
# --------------------------------------------------------------------------
class TestRoutes:
    @pytest.fixture(autouse=True)
    def _setup(self, client):
        from tests.test_organisations import _admin, _create_org, _register

        self.c = client
        self.admin = _admin(client)
        self.a = _register(client, "admin@alpha.example.com")
        self.org = _create_org(client, self.admin, "Alpha (fictif)", "admin@alpha.example.com")

    def test_catalogue_public_aux_connectes(self):
        assert self.c.get("/api/workspaces").status_code == 401
        data = self.c.get("/api/workspaces", headers=self.a).json()
        assert [w["code"] for w in data][:4] == ["general", "banque", "cabinet", "entreprise"]

    def test_espace_par_defaut_puis_changement_par_l_administrateur(self):
        info = self.c.get("/api/org", headers=self.a).json()
        assert info["organization"]["workspace"]["code"] == "general"
        r = self.c.put("/api/org/workspace", headers=self.a, json={"workspace": "banque"})
        assert r.status_code == 200 and r.json()["label"] == "Banque"
        info = self.c.get("/api/org", headers=self.a).json()
        assert info["organization"]["workspace"]["templates"][0]["code"] == "note_conformite"
        logs = self.c.get("/api/audit-logs", headers=self.a,
                          params={"action": "workspace_change"}).json()
        assert logs[0]["details"] == {"from": "general", "to": "banque"}
        assert self.c.put("/api/org/workspace", headers=self.a,
                          json={"workspace": "assurance"}).status_code == 400

    def test_membre_ne_peut_pas_changer_l_espace(self):
        from tests.test_organisations import _invite_and_join

        member = _invite_and_join(self.c, self.a, "m@alpha.example.com", "member")
        assert self.c.put("/api/org/workspace", headers=member,
                          json={"workspace": "cabinet"}).status_code == 403
        solo = self.c.put("/api/org/workspace", headers=self.admin, json={"workspace": "cabinet"})
        assert solo.status_code == 403     # super_admin sans organisation : route admin

    def test_super_admin_invite_un_nouvel_administrateur(self):
        r = self.c.post("/api/admin/organizations", headers=self.admin,
                        json={"name": "Gamma (fictif)", "admin_email": "chef@gamma.example.com"})
        assert r.status_code == 201, r.text
        inv = r.json()["admin_invitation"]
        assert inv["role"] == "org_admin" and inv["accept_path"].startswith("/app.html#invitation=")
        gamma = r.json()["id"]
        orgs = {o["id"]: o for o in self.c.get("/api/admin/organizations",
                                                headers=self.admin).json()}
        assert orgs[gamma]["admins"] == []
        assert orgs[gamma]["pending_admin_invitations"] == ["chef@gamma.example.com"]
        assert orgs[self.org["id"]]["admins"] == ["admin@alpha.example.com"]
        # Le nouvel administrateur crée son compte puis accepte : il devient org_admin.
        from tests.test_organisations import _register

        chef = _register(self.c, "chef@gamma.example.com")
        acc = self.c.post("/api/org/invitations/accept", headers=chef, json={"token": inv["token"]})
        assert acc.status_code == 200, acc.text
        assert self.c.get("/api/org", headers=chef).json()["role"] == "org_admin"
        # Invitation directe depuis la ligne de l'organisation (compte inexistant).
        r = self.c.post(f"/api/admin/organizations/{self.org['id']}/invitations",
                        headers=self.admin, json={"email": "adj@alpha.example.com",
                                                  "role": "org_admin"})
        assert r.status_code == 201 and r.json()["token"]
        assert self.c.post(f"/api/admin/organizations/{self.org['id']}/invitations",
                           headers=self.a, json={"email": "x@alpha.example.com"}
                           ).status_code == 403
        assert self.c.post("/api/admin/organizations/99999/invitations", headers=self.admin,
                           json={"email": "x@alpha.example.com"}).status_code == 404

    def test_super_admin(self):
        r = self.c.patch(f"/api/admin/organizations/{self.org['id']}", headers=self.admin,
                         json={"workspace": "entreprise"})
        assert r.status_code == 200 and r.json()["workspace"] == "entreprise"
        assert self.c.patch(f"/api/admin/organizations/{self.org['id']}", headers=self.admin,
                            json={"workspace": "x"}).status_code == 400

    def test_question_transmet_l_espace_au_moteur(self, monkeypatch):
        from app.engines import orchestrator
        from app.engines.base import Engine, Passage

        seen = []

        class Law(Engine):
            name, label, supported_languages = "law", "Droit", ("fr",)
            collections = frozenset({"djibouti_law"})

            def retrieve(self, q, filters=None, k=5):
                return []

            def answer(self, query, history, ctx):
                seen.append(ctx)
                meta = {"page": "1", "article_label": "Article 2", "document_title": "Code fictif",
                        "legal_status": "in_force", "chunk_index": 0}
                return EngineAnswer(text="Réponse fictive.", engine="law", citations=[Passage(
                    id="law:1", text="t", source_ref="Article 2", metadata=meta, score=1,
                    collection="djibouti_law")])

        monkeypatch.setitem(orchestrator.orchestrator._engines, "law", Law())
        self.c.put("/api/org/workspace", headers=self.a, json={"workspace": "banque"})
        r = self.c.post("/api/chat/ask", headers=self.a,
                        json={"question": "Garanties d'un prêt fictif ?", "engine": "law",
                              "workspace_filter": False})
        assert r.status_code == 200, r.text
        assert seen[-1].workspace == "banque" and seen[-1].workspace_filter is False
        # Contrat historique (PWA/APK) : sans le champ, filtre appliqué par défaut.
        self.c.post("/api/chat/ask", headers=self.a,
                    json={"question": "Garanties d'un prêt fictif ?", "engine": "law"})
        assert seen[-1].workspace_filter is True


# --------------------------------------------------------------------------
# Filtre de domaines dans la recherche hybride (PostgreSQL + pgvector)
# --------------------------------------------------------------------------
@pytest.mark.skipif(not database.IS_POSTGRES, reason="PostgreSQL + pgvector requis")
class TestFiltreDomaines:
    def _search(self, query, domains):
        from app.rag import hybrid_search

        hits = hybrid_search.search(query, k=5, embedder=FakeEmbedder(), reranker=False,
                                    filters=hybrid_search.SearchFilters(domains=domains))
        return [h for h in hits if hybrid_search.is_relevant(h)]

    def _set_domain(self, value):
        with database.get_db() as db:
            db.execute("UPDATE legal_documents SET domain = ? WHERE document_id = 'code-fictif'",
                       (value,))

    def test_texte_sans_domaine_toujours_inclus(self, law_db):
        from tests.test_law_engine import _ingest

        _ingest(FakeEmbedder())
        q = "congé annuel payé du salarié"
        bank = workspaces.domains_for("banque")
        assert self._search(q, bank)                       # domaine NULL : inclus
        self._set_domain("  ")
        assert self._search(q, bank)                       # domaine vide : inclus
        self._set_domain("Travail")
        assert self._search(q, bank) == []                 # autre domaine : écarté
        assert self._search(q, None)                       # filtre élargi : retrouvé
        assert self._search(q, workspaces.domains_for("entreprise"))
        self._set_domain("Sûretés ")
        assert self._search(q, bank)                       # accents et espaces repliés

    def test_ancienne_valeur_conservee_nouvelle_valeur_controlee(self, law_db):
        from app.rag import law_store
        from tests.test_law_engine import _ingest

        _ingest(FakeEmbedder())
        self._set_domain("Banque et finance")              # saisie libre d'avant la phase 9
        with database.get_db() as db:
            pk = db.execute("SELECT id FROM legal_documents WHERE document_id = 'code-fictif'"
                            ).fetchone()["id"]
        # Le formulaire renvoie la valeur actuelle : ni refus ni réécriture.
        law_store.update_document_meta(pk, {"domain": "Banque et finance", "title": "Code fictif"},
                                       "admin@xeer.ai")
        with pytest.raises(law_store.LawStoreError, match="hors de la liste"):
            law_store.update_document_meta(pk, {"domain": "bancair"}, "admin@xeer.ai")
        law_store.update_document_meta(pk, {"domain": "Bancaire"}, "admin@xeer.ai")
        with database.get_db() as db:
            assert db.execute("SELECT domain FROM legal_documents WHERE id = ?",
                              (pk,)).fetchone()["domain"] == "bancaire"

    def test_document_nomme_explicitement(self, law_db):
        from app.rag import hybrid_search
        from tests.test_law_engine import _ingest

        _ingest(FakeEmbedder())
        self._set_domain("travail")
        with database.get_db() as db:
            ids = hybrid_search.exact_hits(
                db, "Que dit l'article 2 du Code fictif de test ?",
                hybrid_search.SearchFilters(domains=workspaces.domains_for("banque")))
        assert ids, "la référence explicite ne doit pas être masquée par l'espace"

