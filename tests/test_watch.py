"""Phase 10 : veille réglementaire (articles suivis, alertes).

Backlog : « alerte quand un document publié modifie un article suivi ».
Corpus 100 % fictif (tests/law_fakes.py).
"""
import pytest

from app import config, database
from app.rag import law_store
from app.services import watch
from tests.law_fakes import FICTIONAL_PAGES, FakeEmbedder
from tests.test_email_notifications import smtp  # noqa: F401  (fixture)
from tests.test_law_engine import ADMIN, _ingest, law_db  # noqa: F401  (fixture)
from tests.test_organisations import _register

pg = pytest.mark.skipif(not database.IS_POSTGRES, reason="PostgreSQL + pgvector requis")

V2_PAGES = [
    (1, FICTIONAL_PAGES[0][1].replace("trente jours", "trente-cinq jours")),
    FICTIONAL_PAGES[1],
    (3, """Journal de test - page
Article 5 : Les dispositions fictives relatives aux primes de rendement sont
supprimées.
"""),
]
AMENDING_PAGES = [(1, """LOI FICTIVE N° 99
Article 1er : L'article 4 du code fictif de test est modifié : la durée hebdomadaire
fictive est fixée à trente-huit heures.
""")]


def test_desactivee_par_defaut(client):
    headers = _register(client, "veille@x.example.com")
    assert config.REGULATORY_WATCH_ENABLED is False
    r = client.get("/api/watch/status", headers=headers).json()
    assert r["available"] is False and r["unread"] == 0
    assert client.get("/api/watch/follows", headers=headers).status_code == 503
    assert client.get("/api/watch/status").status_code == 401


def test_difference_mot_a_mot():
    diff = watch._diff("droit à trente jours ouvrables", "droit à trente-cinq jours ouvrables")
    assert ["delete", "trente "] in diff and ["insert", "trente-cinq "] in diff
    assert "".join(t for op, t in diff if op != "insert") == "droit à trente jours ouvrables"


@pg
class TestVeille:
    @pytest.fixture(autouse=True)
    def _setup(self, client, law_db, monkeypatch):  # noqa: F811
        monkeypatch.setattr(config, "REGULATORY_WATCH_ENABLED", True)
        with database.get_db() as db:
            if not watch._tables_exist(db):
                pytest.skip("migration 0010 absente")
        self.c = client
        self.u = _register(client, "juriste@x.example.com")
        self.other = _register(client, "autre@x.example.com")
        self.emb = FakeEmbedder()
        self.v1 = _ingest(self.emb)

    def _article(self, number, version_id=None):
        with database.get_db() as db:
            return db.execute(
                "SELECT id FROM legal_articles WHERE version_id = ? AND article_number = ? "
                "ORDER BY position LIMIT 1",
                (version_id or self.v1["version_id"], number)).fetchone()["id"]

    def _follow(self, number, headers=None):
        r = self.c.post("/api/watch/follows", headers=headers or self.u,
                        json={"article_id": self._article(number)})
        assert r.status_code == 201, r.text
        return r.json()

    def _alerts(self, headers=None):
        return self.c.get("/api/watch/alerts", headers=headers or self.u).json()

    def test_suivre_un_article(self):
        out = self._follow("2")
        assert out == {"document_id": "code-fictif", "title": "Code fictif de test",
                       "scope": "article", "article_number": "2",
                       "article_label": out["article_label"], "following": True}
        self._follow("2")                                   # idempotent
        follows = self.c.get("/api/watch/follows", headers=self.u).json()
        assert len(follows) == 1 and follows[0]["published"] and follows[0]["unread"] == 0
        by = self.c.get(f"/api/watch/follows/by-article/{self._article('2')}",
                        headers=self.u).json()
        assert by["document_follow_id"] is None
        fid = by["follow_id"]
        assert fid == follows[0]["id"]
        # Isolation : un autre compte ne voit ni ne supprime ce suivi.
        assert self.c.get("/api/watch/follows", headers=self.other).json() == []
        assert self.c.delete(f"/api/watch/follows/{fid}", headers=self.other).status_code == 404
        assert self.c.delete(f"/api/watch/follows/{fid}", headers=self.u).status_code == 200
        assert self.c.get("/api/watch/follows", headers=self.u).json() == []

    def _follow_doc(self, headers=None):
        r = self.c.post("/api/watch/follows", headers=headers or self.u,
                        json={"article_id": self._article("3"), "scope": "document"})
        assert r.status_code == 201, r.text
        assert r.json()["scope"] == "document" and r.json()["article_number"] is None
        return r.json()

    def test_suivre_le_texte_entier(self):
        self._follow_doc()
        self._follow_doc()                                  # idempotent
        self._follow("2")                                   # article ET texte : deux suivis
        follows = self.c.get("/api/watch/follows", headers=self.u).json()
        assert sorted(f["scope"] for f in follows) == ["article", "document"]
        doc = next(f for f in follows if f["scope"] == "document")
        assert doc["published"] and doc["article_number"] is None
        by = self.c.get(f"/api/watch/follows/by-article/{self._article('6')}",
                        headers=self.u).json()
        assert by == {"follow_id": None, "document_follow_id": doc["id"]}
        assert self.c.post("/api/watch/follows", headers=self.u,
                           json={"article_id": self._article("2"), "scope": "chapitre"}
                           ).status_code == 422

    def test_texte_entier_nouvelle_version(self):
        self._follow_doc()
        v2 = _ingest(self.emb, pages=V2_PAGES, checksum="c" * 64)
        [alert] = self._alerts()
        assert alert["kind"] == "new_version" and alert["article_number"] is None
        assert alert["details"]["counts"] == {"modified": 1, "added": 0, "removed": 1}
        assert [(c["article_number"], c["change"]) for c in alert["details"]["changes"]] == [
            ("2", "modified"), ("6", "removed")]
        detail = self.c.get(f"/api/watch/alerts/{alert['id']}", headers=self.u).json()
        art2 = detail["changes"][0]
        assert ["insert", "trente-cinq "] in art2["diff"]
        assert art2["article_id"] == self._article("2", v2["version_id"])
        assert detail["changes"][1]["new_text"] is None and detail["changes"][1]["old_text"]
        # Republier sans changement de texte : aucune alerte de plus.
        _ingest(self.emb, pages=V2_PAGES, checksum="f" * 64)
        assert len(self._alerts()) == 1

    def test_texte_entier_acte_modificatif_et_statut(self):
        self._follow_doc()
        _ingest(self.emb, pages=AMENDING_PAGES, document_id="loi-fictive-99",
                title="Loi fictive n° 99", checksum="d" * 64)
        for number in ("4", "6"):
            law_store.record_amendment(target_article_id=self._article(number),
                                       amending_document_id="loi-fictive-99", effect="amended",
                                       note="Loi fictive n° 99", actor=ADMIN)
        assert sorted(a["article_number"] for a in self._alerts()) == ["4", "6"]
        law_store.set_legal_status(self.v1["version_id"], "in_force", ADMIN, "JO fictif",
                                   ["3", "10", "2"])
        status = [a for a in self._alerts() if a["kind"] == "status_changed"]
        assert len(status) == 1 and status[0]["details"]["articles"] == ["2", "3", "10"]

    def test_article_non_publie_ne_peut_pas_etre_suivi(self):
        draft = _ingest(self.emb, document_id="brouillon", publish=False,
                        title="Brouillon fictif", checksum="b" * 64)
        r = self.c.post("/api/watch/follows", headers=self.u,
                        json={"article_id": self._article("2", draft["version_id"])})
        assert r.status_code == 404

    def test_nouvelle_version_publiee(self):
        for n in ("2", "3", "6"):
            self._follow(n)
        self._follow("2", self.other)
        v2 = _ingest(self.emb, pages=V2_PAGES, checksum="c" * 64)
        alerts = self._alerts()
        assert sorted((a["article_number"], a["kind"]) for a in alerts) == [
            ("2", "modified"), ("6", "removed")]            # article 3 inchangé : rien
        assert all(a["version_id"] == v2["version_id"] for a in alerts)
        status = self.c.get("/api/watch/status", headers=self.u).json()
        assert status == {"available": True, "reason": None, "unread": 2,
                          "email_available": False, "watch_email": False}
        modified = next(a for a in alerts if a["kind"] == "modified")
        detail = self.c.get(f"/api/watch/alerts/{modified['id']}", headers=self.u).json()
        assert "trente jours" in detail["old_text"] and "trente-cinq jours" in detail["new_text"]
        assert ["insert", "trente-cinq "] in detail["diff"]
        assert detail["article_id"] == self._article("2", v2["version_id"])
        assert self.c.get("/api/watch/status", headers=self.u).json()["unread"] == 1
        removed = next(a for a in alerts if a["kind"] == "removed")
        detail = self.c.get(f"/api/watch/alerts/{removed['id']}", headers=self.u).json()
        assert detail["new_text"] is None and detail["diff"] is None
        # Chaque compte ne lit que ses alertes.
        assert len(self._alerts(self.other)) == 1
        assert self.c.get(f"/api/watch/alerts/{modified['id']}",
                          headers=self.other).status_code == 404
        assert self.c.post("/api/watch/alerts/read-all", headers=self.other).json() == {"marked": 1}
        # Le suivi survit à la nouvelle version.
        follows = self.c.get("/api/watch/follows", headers=self.u).json()
        assert {f["article_number"]: f["published"] for f in follows} == {
            "2": True, "3": True, "6": False}

    def test_acte_modificatif_publie(self):
        self._follow("4")
        amending = _ingest(self.emb, pages=AMENDING_PAGES, document_id="loi-fictive-99",
                           publish=False, title="Loi fictive n° 99", checksum="d" * 64)
        law_store.record_amendment(target_article_id=self._article("4"),
                                   amending_document_id="loi-fictive-99", effect="amended",
                                   note="Article 1er de la loi fictive n° 99", actor=ADMIN,
                                   amending_article_number="1")
        assert self._alerts() == []                         # acte non encore publié
        law_store.transition(amending["version_id"], "validate", ADMIN)
        law_store.transition(amending["version_id"], "publish", ADMIN)
        alerts = self._alerts()
        assert [(a["kind"], a["article_number"]) for a in alerts] == [("amended", "4")]
        assert alerts[0]["details"]["amending_title"] == "Loi fictive n° 99"
        assert alerts[0]["details"]["note"] == "Article 1er de la loi fictive n° 99"
        # Nouvelle version de l'acte : pas de doublon.
        again = _ingest(self.emb, pages=AMENDING_PAGES + [(2, "Article 2 : Fin fictive.")],
                        document_id="loi-fictive-99", title="Loi fictive n° 99",
                        checksum="e" * 64)
        assert again["version_id"] and len(self._alerts()) == 1

    def test_acte_deja_publie_alerte_immediate(self):
        self._follow("6")
        _ingest(self.emb, pages=AMENDING_PAGES, document_id="loi-fictive-99",
                title="Loi fictive n° 99", checksum="d" * 64)
        law_store.record_amendment(target_article_id=self._article("6"),
                                   amending_document_id="loi-fictive-99", effect="repealed",
                                   note="Abrogation fictive", actor=ADMIN)
        assert [a["kind"] for a in self._alerts()] == ["repealed"]

    def test_statut_juridique_documente(self):
        self._follow("3")
        self._follow("5")
        law_store.set_legal_status(self.v1["version_id"], "in_force", ADMIN,
                                   "JO fictif n° 1", ["3"])
        alerts = self._alerts()
        assert [(a["kind"], a["article_number"]) for a in alerts] == [("status_changed", "3")]
        assert alerts[0]["details"] == {"article_label": alerts[0]["details"]["article_label"],
                                        "legal_status": "in_force", "reason": "JO fictif n° 1"}

    def test_une_erreur_de_veille_ne_bloque_pas_la_publication(self, monkeypatch):
        self._follow("2")

        def boom(*args):
            raise RuntimeError("panne simulée")

        monkeypatch.setattr(watch, "_publish", boom)
        v2 = _ingest(self.emb, pages=V2_PAGES, checksum="c" * 64)
        with database.get_db() as db:
            status = db.execute("SELECT validation_status FROM legal_document_versions "
                                "WHERE id = ?", (v2["version_id"],)).fetchone()
        assert dict(status)["validation_status"] == "published"
        assert self._alerts() == []

    def test_alertes_par_email_si_consentement(self, smtp):  # noqa: F811
        """Phase 18 : une publication remplit le récapitulatif des comptes qui l'ont demandé."""
        from app.notify import outbox

        self._follow("2")
        self._follow("2", self.other)                       # sans consentement
        uid = self.c.get("/api/auth/me", headers=self.u).json()["id"]
        assert self.c.put("/api/watch/email", headers=self.u,
                          json={"watch_email": True}).status_code == 200
        _ingest(self.emb, pages=V2_PAGES, checksum="c" * 64)
        with database.get_db() as db:
            rows = [dict(r) for r in db.execute(
                "SELECT user_id, subject, body_text, status FROM email_outbox").fetchall()]
        assert len(rows) == 1 and rows[0]["user_id"] == uid
        assert "Code fictif de test, article 2" in rows[0]["body_text"]
        assert outbox.drain()["sent"] == 1
        assert smtp.sent[0]["To"] == "juriste@x.example.com"

    def test_panne_email_ne_bloque_pas_la_veille(self, smtp, monkeypatch):  # noqa: F811
        from app.notify import outbox

        self._follow("2")
        self.c.put("/api/watch/email", headers=self.u, json={"watch_email": True})

        def boom(*args, **kwargs):
            raise RuntimeError("panne simulée")

        monkeypatch.setattr(outbox, "_insert", boom)
        _ingest(self.emb, pages=V2_PAGES, checksum="c" * 64)
        assert [a["kind"] for a in self._alerts()] == ["modified"]   # alerte écrite quand même
