"""Phase 6 : organisations, rôles, invitations, quotas, audit, documents privés.

Les tests d'ISOLATION (classe TestIsolationDocumentsPrives, PostgreSQL) sont
obligatoires : un utilisateur de l'organisation A ne peut ni lister, ni
rechercher, ni télécharger un document de B, y compris via la recherche
vectorielle et en forgeant des identifiants.

Toutes les données sont FICTIVES (organisations, documents, personnes).
"""
import base64
import os
from datetime import datetime, timedelta, timezone

import pytest

from app import config, database, permissions
from app.database import get_db
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD
from tests.law_fakes import FakeEmbedder, ScriptedProvider

PASSWORD = "MotDePasseTest2026"


# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------
def _register(client, email):
    r = client.post("/api/auth/register", json={"email": email, "password": PASSWORD,
                                                "full_name": email.split("@")[0]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _admin(client):
    r = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _create_org(client, admin, name, admin_email, **extra):
    r = client.post("/api/admin/organizations", headers=admin,
                    json={"name": name, "admin_email": admin_email, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _invite_and_join(client, org_admin, email, role):
    headers = _register(client, email)
    r = client.post("/api/org/invitations", headers=org_admin, json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    r = client.post("/api/org/invitations/accept", headers=headers,
                    json={"token": r.json()["token"]})
    assert r.status_code == 200, r.text
    return headers


@pytest.fixture
def two_orgs(client):
    """Deux organisations fictives A et B, chacune avec un org_admin."""
    admin = _admin(client)
    a_admin = _register(client, "admin@alpha.example.com")
    b_admin = _register(client, "admin@beta.example.com")
    org_a = _create_org(client, admin, "Cabinet Alpha (fictif)", "admin@alpha.example.com")
    org_b = _create_org(client, admin, "Société Beta (fictive)", "admin@beta.example.com")
    return {"admin": admin, "a": org_a, "b": org_b, "a_admin": a_admin, "b_admin": b_admin}


def _user_id(email):
    with get_db() as db:
        return dict(db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone())["id"]


# --------------------------------------------------------------------------
# Rôles et permissions (module unique)
# --------------------------------------------------------------------------
class TestPermissions:
    def test_cinq_roles_seulement(self):
        assert permissions.ORG_ROLES == ("org_admin", "legal_editor", "member", "read_only")
        assert permissions.SUPER_ADMIN_ROLES == {"admin", "super_admin"}

    def test_matrice(self):
        m = permissions.Membership(organization_id=1, role="member", organization_name="A",
                                   plan_code="organization", monthly_quota=None,
                                   status="active",
                                   features=permissions.plan_features("organization"))
        assert permissions.org_allows(m, "chat.ask")
        assert permissions.org_allows(m, "org.documents.search")
        assert not permissions.org_allows(m, "org.documents.upload")
        assert not permissions.org_allows(m, "org.audit.view")
        m.role = "read_only"
        assert not permissions.org_allows(m, "chat.ask")
        assert permissions.org_allows(m, "org.documents.list")
        assert not permissions.org_allows(m, "org.documents.search")
        m.role = "legal_editor"
        assert permissions.org_allows(m, "org.documents.upload")
        assert not permissions.org_allows(m, "org.members.manage")
        m.role = "org_admin"
        assert permissions.org_allows(m, "org.audit.view")
        m.status = "suspended"
        assert not permissions.org_allows(m, "chat.ask")

    def test_drapeau_d_offre(self):
        m = permissions.Membership(organization_id=1, role="org_admin", organization_name="A",
                                   plan_code="organization_research", monthly_quota=None,
                                   status="active",
                                   features=permissions.plan_features("organization_research"))
        assert not permissions.org_allows(m, "org.documents.upload")
        assert permissions.org_allows(m, "org.audit.view")


# --------------------------------------------------------------------------
# Offres : configuration seulement, tarifs et paiements intacts
# --------------------------------------------------------------------------
class TestOffres:
    def test_tarifs_existants_inchanges(self):
        assert config.PLANS == {
            "free": {"name": "Gratuit", "price_usd": 0, "quota": 3},
            "premium": {"name": "Premium", "price_usd": 10, "quota": None},
            "organization": {"name": "Organisation", "price_usd": None, "quota": None},
        }
        assert config.PREMIUM_PRICE_USD == 10.0

    def test_offres_organisation_sans_prix(self):
        for code, plan in config.ORG_PLANS.items():
            assert "price_usd" not in plan and "price" not in plan, code
            assert set(plan["features"]) == {"law_engine", "comparison", "org_documents",
                                             "audit_logs", "contract_analysis",
                                             "document_generation"}

    def test_route_des_tarifs_inchangee(self, client):
        plans = client.get("/api/billing/plans").json()
        ids = [p["id"] for p in (plans["plans"] if isinstance(plans, dict) else plans)]
        assert "organization_research" not in ids


# --------------------------------------------------------------------------
# Organisations, invitations, rôles
# --------------------------------------------------------------------------
class TestOrganisations:
    def test_creation_et_mon_organisation(self, client, two_orgs):
        me = client.get("/api/org", headers=two_orgs["a_admin"]).json()
        assert me["organization"]["name"] == "Cabinet Alpha (fictif)"
        assert me["role"] == "org_admin"
        assert "org.audit.view" in me["permissions"]
        solo = _register(client, "solo@solo.example.com")
        assert client.get("/api/org", headers=solo).json()["organization"] is None

    def test_creation_reservee_au_super_admin(self, client, two_orgs):
        r = client.post("/api/admin/organizations", headers=two_orgs["a_admin"],
                        json={"name": "Pirate"})
        assert r.status_code == 403

    def test_invitation_parcours(self, client, two_orgs):
        a = two_orgs["a_admin"]
        invitee = _register(client, "juriste@alpha.example.com")
        r = client.post("/api/org/invitations", headers=a,
                        json={"email": "juriste@alpha.example.com", "role": "legal_editor"})
        token = r.json()["token"]
        # Seul le hachage est stocké.
        with get_db() as db:
            stored = [dict(x)["token_hash"] for x in
                      db.execute("SELECT token_hash FROM organization_invitations").fetchall()]
        assert token not in stored
        # Un autre compte ne peut pas utiliser l'invitation.
        other = _register(client, "intrus@solo.example.com")
        r = client.post("/api/org/invitations/accept", headers=other, json={"token": token})
        assert r.status_code == 404
        r = client.post("/api/org/invitations/accept", headers=invitee, json={"token": token})
        assert r.status_code == 200 and r.json()["role"] == "legal_editor"
        # Réutilisation impossible.
        r = client.post("/api/org/invitations/accept", headers=invitee, json={"token": token})
        assert r.status_code == 404

    def test_invitation_revoquee_ou_expiree(self, client, two_orgs):
        a = two_orgs["a_admin"]
        h = _register(client, "x@alpha.example.com")
        inv = client.post("/api/org/invitations", headers=a,
                          json={"email": "x@alpha.example.com", "role": "member"}).json()
        assert client.delete(f"/api/org/invitations/{inv['id']}", headers=a).status_code == 200
        assert client.post("/api/org/invitations/accept", headers=h,
                           json={"token": inv["token"]}).status_code == 404
        inv = client.post("/api/org/invitations", headers=a,
                          json={"email": "x@alpha.example.com", "role": "member"}).json()
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with get_db() as db:
            db.execute("UPDATE organization_invitations SET expires_at = ? WHERE id = ?",
                       (past, inv["id"]))
        assert client.post("/api/org/invitations/accept", headers=h,
                           json={"token": inv["token"]}).status_code == 404

    def test_un_compte_une_organisation(self, client, two_orgs):
        r = client.post("/api/org/invitations", headers=two_orgs["b_admin"],
                        json={"email": "admin@alpha.example.com", "role": "member"})
        r = client.post("/api/org/invitations/accept", headers=two_orgs["a_admin"],
                        json={"token": r.json()["token"]})
        assert r.status_code == 409

    def test_changement_de_role_et_dernier_admin(self, client, two_orgs):
        a = two_orgs["a_admin"]
        _invite_and_join(client, a, "m@alpha.example.com", "member")
        uid = _user_id("m@alpha.example.com")
        r = client.patch(f"/api/org/members/{uid}", headers=a, json={"role": "read_only"})
        assert r.status_code == 200
        r = client.patch(f"/api/org/members/{uid}", headers=a, json={"role": "chef"})
        assert r.status_code == 400
        me = _user_id("admin@alpha.example.com")
        r = client.patch(f"/api/org/members/{me}", headers=a, json={"role": "member"})
        assert r.status_code == 409   # dernier org_admin
        logs = client.get("/api/audit-logs", headers=a, params={"action": "role_change"}).json()
        assert logs[0]["details"] == {"from": "member", "to": "read_only"}
        assert logs[0]["target_id"] == str(uid)

    def test_membre_ne_gere_pas(self, client, two_orgs):
        m = _invite_and_join(client, two_orgs["a_admin"], "m@alpha.example.com", "member")
        assert client.get("/api/org/members", headers=m).status_code == 403
        assert client.post("/api/org/invitations", headers=m,
                           json={"email": "y@alpha.example.com", "role": "org_admin"}).status_code == 403
        assert client.get("/api/audit-logs", headers=m).status_code == 403

    def test_identifiants_forges_entre_organisations(self, client, two_orgs):
        """L'org_admin de A ne peut agir sur un membre ou une invitation de B."""
        b_member = _invite_and_join(client, two_orgs["b_admin"], "m@beta.example.com", "member")
        assert b_member
        uid_b = _user_id("m@beta.example.com")
        a = two_orgs["a_admin"]
        assert client.patch(f"/api/org/members/{uid_b}", headers=a,
                            json={"role": "org_admin"}).status_code == 404
        assert client.delete(f"/api/org/members/{uid_b}", headers=a).status_code == 404
        inv_b = client.post("/api/org/invitations", headers=two_orgs["b_admin"],
                            json={"email": "z@beta.example.com", "role": "member"}).json()
        assert client.delete(f"/api/org/invitations/{inv_b['id']}", headers=a).status_code == 404
        listed = [m["email"] for m in client.get("/api/org/members", headers=a).json()]
        assert listed == ["admin@alpha.example.com"]
        assert all(i["organization_id"] == two_orgs["a"]["id"]
                   for i in client.get("/api/org/invitations", headers=a).json())


# --------------------------------------------------------------------------
# Journal d'audit
# --------------------------------------------------------------------------
class TestAudit:
    def test_connexion_journalisee(self, client, two_orgs):
        client.post("/api/auth/login", json={"email": "admin@alpha.example.com", "password": PASSWORD})
        client.post("/api/auth/login", json={"email": "admin@alpha.example.com", "password": "faux"})
        logs = client.get("/api/audit-logs", headers=two_orgs["a_admin"]).json()
        actions = [x["action"] for x in logs]
        assert "login" in actions and "login_failed" in actions
        assert all(x["organization_id"] == two_orgs["a"]["id"] for x in logs)

    def test_cloisonnement_du_journal(self, client, two_orgs):
        client.post("/api/auth/login", json={"email": "admin@beta.example.com", "password": PASSWORD})
        a = two_orgs["a_admin"]
        logs = client.get("/api/audit-logs", headers=a).json()
        assert all(x["organization_id"] == two_orgs["a"]["id"] for x in logs)
        assert "admin@beta.example.com" not in [x["actor_email"] for x in logs]
        r = client.get("/api/audit-logs", headers=a,
                       params={"organization_id": two_orgs["b"]["id"]})
        assert r.status_code == 403
        # super_admin : tout, ou une organisation choisie.
        su = two_orgs["admin"]
        all_logs = client.get("/api/audit-logs", headers=su).json()
        assert {x["organization_id"] for x in all_logs} >= {two_orgs["a"]["id"],
                                                             two_orgs["b"]["id"]}
        only_b = client.get("/api/audit-logs", headers=su,
                            params={"organization_id": two_orgs["b"]["id"]}).json()
        assert only_b and all(x["organization_id"] == two_orgs["b"]["id"] for x in only_b)

    def test_consultation_et_export(self, client, two_orgs):
        a = two_orgs["a_admin"]
        r = client.post("/api/chat/ask", headers=a, json={"question": "Waa maxay xeer?"})
        assert r.status_code == 200, r.text
        conv = r.json()["conversation_id"]
        r = client.post("/api/audit-logs/events", headers=a,
                        json={"action": "export", "conversation_id": conv, "format": "pdf"})
        assert r.status_code == 204
        assert client.post("/api/audit-logs/events", headers=a,
                           json={"action": "role_change"}).status_code == 400
        logs = client.get("/api/audit-logs", headers=a).json()
        consult = next(x for x in logs if x["action"] == "consultation")
        assert consult["target_id"] == conv and consult["details"]["engine"] == "xeer"
        # Jamais le texte de la question dans le journal.
        assert all("Waa maxay" not in str(x) for x in logs)
        assert any(x["action"] == "export" for x in logs)


# --------------------------------------------------------------------------
# Quotas et rôles sur la route de question
# --------------------------------------------------------------------------
class TestQuestions:
    def test_lecture_seule_ne_pose_pas_de_question(self, client, two_orgs):
        ro = _invite_and_join(client, two_orgs["a_admin"], "ro@alpha.example.com", "read_only")
        r = client.post("/api/chat/ask", headers=ro, json={"question": "Waa maxay xeer?"})
        assert r.status_code == 403

    def test_quota_partage_de_l_organisation(self, client, two_orgs):
        su = two_orgs["admin"]
        client.patch(f"/api/admin/organizations/{two_orgs['a']['id']}", headers=su,
                     json={"monthly_quota": 2})
        a = two_orgs["a_admin"]
        m = _invite_and_join(client, a, "m@alpha.example.com", "member")
        assert client.post("/api/chat/ask", headers=a,
                           json={"question": "Waa maxay xeer?"}).status_code == 200
        assert client.post("/api/chat/ask", headers=m,
                           json={"question": "Waa maxay xeer?"}).status_code == 200
        r = client.post("/api/chat/ask", headers=m, json={"question": "Waa maxay xeer?"})
        assert r.status_code == 402 and "organisation" in r.json()["detail"]
        # L'organisation B n'est pas touchée.
        assert client.post("/api/chat/ask", headers=two_orgs["b_admin"],
                           json={"question": "Waa maxay xeer?"}).status_code == 200

    def test_membre_invite_couvert_par_l_organisation(self, client, two_orgs):
        """Un compte gratuit (3 questions) invité n'est plus limité à 3 : l'organisation paie."""
        m = _invite_and_join(client, two_orgs["a_admin"], "m@alpha.example.com", "member")
        for _ in range(config.PLANS["free"]["quota"] + 1):
            assert client.post("/api/chat/ask", headers=m,
                               json={"question": "Waa maxay xeer?"}).status_code == 200

    def test_compte_sans_organisation_inchange(self, client):
        h = _register(client, "solo@solo.example.com")
        for _ in range(config.PLANS["free"]["quota"]):
            assert client.post("/api/chat/ask", headers=h,
                               json={"question": "Waa maxay xeer?"}).status_code == 200
        assert client.post("/api/chat/ask", headers=h,
                           json={"question": "Waa maxay xeer?"}).status_code == 402

    def test_option_documents_reservee(self, client, two_orgs):
        solo = _register(client, "solo@solo.example.com")
        r = client.post("/api/chat/ask", headers=solo,
                        json={"question": "x", "engine": "xeer", "include_org_documents": True})
        assert r.status_code == 400   # jamais avec le moteur Xeer
        a = two_orgs["a_admin"]
        r = client.post("/api/chat/ask", headers=a,
                        json={"question": "x", "include_org_documents": True})
        assert r.status_code == 400

    def test_organisation_suspendue(self, client, two_orgs):
        client.patch(f"/api/admin/organizations/{two_orgs['a']['id']}",
                     headers=two_orgs["admin"], json={"status": "suspended"})
        r = client.post("/api/chat/ask", headers=two_orgs["a_admin"],
                        json={"question": "Waa maxay xeer?"})
        assert r.status_code == 403
        assert client.get("/api/org/members", headers=two_orgs["a_admin"]).status_code == 403


def test_reprise_super_admin_et_admin_historique(client):
    """Le rôle historique « admin » vaut super_admin, sans renommer aucun compte."""
    admin = _admin(client)
    assert client.get("/api/admin/organizations", headers=admin).status_code == 200
    with get_db() as db:
        role = dict(db.execute("SELECT role FROM users WHERE email = ?",
                               (ADMIN_EMAIL,)).fetchone())["role"]
    assert role == "admin"


# --------------------------------------------------------------------------
# Documents privés : ISOLATION (PostgreSQL + pgvector)
# --------------------------------------------------------------------------
def _pg_ready() -> bool:
    if not database.IS_POSTGRES:
        return False
    try:
        with get_db() as db:
            return db.execute("SELECT to_regclass('document_chunks') IS NOT NULL AS ok"
                              ).fetchone()["ok"]
    except Exception:  # noqa: BLE001
        return False


pg = pytest.mark.skipif(not database.IS_POSTGRES, reason="PostgreSQL + pgvector requis")

DOC_A = ("CONTRAT DE BAIL FICTIF ALPHA. La clause de résiliation anticipée du bail commercial "
         "prévoit un préavis de quatre-vingt-dix jours pour l'entrepôt Alpha.")
DOC_B = ("RÈGLEMENT INTÉRIEUR FICTIF BETA. La pause déjeuner du personnel de la société Beta "
         "dure quarante-cinq minutes.")


@pg
class TestIsolationDocumentsPrives:
    @pytest.fixture(autouse=True)
    def _setup(self, client, two_orgs, monkeypatch):
        if not _pg_ready():
            pytest.skip("tables de la phase 6 absentes (extension vector non installée)")
        from app.rag import embeddings

        monkeypatch.setattr(config, "ORG_DOCS_ENCRYPTION_KEY",
                            base64.urlsafe_b64encode(os.urandom(32)).decode())
        monkeypatch.setattr(config, "LAW_MIN_SIMILARITY", 0.05)
        monkeypatch.setattr("app.safety.injection_filter.build_detector", lambda: None)
        embeddings.set_embedder(FakeEmbedder())
        self.c = client
        self.o = two_orgs
        self.doc_a = self._upload(two_orgs["a_admin"], DOC_A, "bail-alpha.txt", "Bail Alpha")
        self.doc_b = self._upload(two_orgs["b_admin"], DOC_B, "reglement-beta.txt",
                                  "Règlement Beta")
        yield
        embeddings.set_embedder(None)

    def _upload(self, headers, text, filename, title):
        r = self.c.post("/api/org/documents", params={"title": title}, content=text.encode(),
                        headers={**headers, "X-Filename": filename,
                                 "Content-Type": "application/octet-stream"})
        assert r.status_code == 201, r.text
        return r.json()

    # --- Lister ---------------------------------------------------------
    def test_lister(self):
        a = self.c.get("/api/org/documents", headers=self.o["a_admin"]).json()
        b = self.c.get("/api/org/documents", headers=self.o["b_admin"]).json()
        assert [d["id"] for d in a] == [self.doc_a["id"]]
        assert [d["id"] for d in b] == [self.doc_b["id"]]

    def test_sans_organisation_rien(self):
        solo = _register(self.c, "solo@solo.example.com")
        assert self.c.get("/api/org/documents", headers=solo).status_code == 403

    # --- Identifiants forgés ---------------------------------------------
    def test_identifiants_forges(self):
        b = self.o["b_admin"]
        a_id = self.doc_a["id"]
        assert self.c.get(f"/api/org/documents/{a_id}", headers=b).status_code == 404
        assert self.c.get(f"/api/org/documents/{a_id}/download", headers=b).status_code == 404
        assert self.c.delete(f"/api/org/documents/{a_id}", headers=b).status_code == 404
        # Le document de A est intact.
        r = self.c.get(f"/api/org/documents/{a_id}/download", headers=self.o["a_admin"])
        assert r.status_code == 200 and r.content == DOC_A.encode()

    def test_parametre_organisation_ignore(self):
        """Un paramètre organization_id forgé n'a aucun effet : l'organisation vient du compte."""
        r = self.c.get("/api/org/documents", headers=self.o["b_admin"],
                       params={"organization_id": self.o["a"]["id"]})
        assert [d["id"] for d in r.json()] == [self.doc_b["id"]]

    # --- Recherche vectorielle et plein texte ------------------------------
    def test_recherche_vectorielle(self):
        from app.orgs import documents

        query = "clause de résiliation anticipée du bail commercial entrepôt Alpha"
        hits_a = documents.search(self.o["a"]["id"], query, reranker=False)
        assert hits_a and all(h.row["organization_id"] == self.o["a"]["id"] for h in hits_a)
        # Même question, mots exacts du document de A : B ne trouve rien de A.
        hits_b = documents.search(self.o["b"]["id"], query, reranker=False)
        assert all(h.row["organization_id"] == self.o["b"]["id"] for h in hits_b)
        assert all("Alpha" not in h.row["text"] for h in hits_b)

    def test_rls_sans_contexte_et_contexte_croise(self):
        from app.orgs import documents

        with get_db() as db:   # aucun contexte : la RLS ne laisse rien voir
            assert dict(db.execute("SELECT count(*) AS n FROM document_chunks").fetchone())["n"] == 0
            assert dict(db.execute("SELECT count(*) AS n FROM org_files").fetchone())["n"] == 0
        with get_db() as db:   # contexte B, requête SANS filtre explicite : B seulement
            documents.org_scope(db, self.o["b"]["id"])
            orgs = {dict(r)["organization_id"] for r in
                    db.execute("SELECT organization_id FROM document_chunks").fetchall()}
            assert orgs == {self.o["b"]["id"]}
            # Requête forgée visant A sous le contexte B : rien.
            n = db.execute("SELECT count(*) AS n FROM org_documents WHERE id = ?",
                           (self.doc_a["id"],)).fetchone()
            assert dict(n)["n"] == 0

    def test_appels_internes_forges(self):
        from app.orgs import documents

        with pytest.raises(documents.OrgDocumentError) as exc:
            documents.download(self.o["b"]["id"], self.doc_a["id"])
        assert exc.value.status == 404
        assert documents.get_document(self.o["b"]["id"], self.doc_a["id"]) is None
        with pytest.raises(documents.OrgDocumentError):
            documents.delete(self.o["b"]["id"], self.doc_a["id"])

    # --- Stockage ---------------------------------------------------------
    def test_stockage_prefixe_et_chiffre(self):
        from app.orgs import crypto, documents

        with get_db() as db:
            documents.org_scope(db, self.o["a"]["id"])
            row = dict(db.execute("SELECT storage_key, data FROM org_files").fetchone())
        assert row["storage_key"].startswith(f"org/{self.o['a']['id']}/")
        blob = bytes(row["data"])
        assert b"BAIL" not in blob and b"Alpha" not in blob
        with pytest.raises(crypto.OrgCryptoError):
            crypto.decrypt(self.o["b"]["id"], row["storage_key"], blob)
        assert crypto.decrypt(self.o["a"]["id"], row["storage_key"], blob) == DOC_A.encode()

    def test_doublon_par_organisation(self):
        r = self.c.post("/api/org/documents", params={"title": "Bail"}, content=DOC_A.encode(),
                        headers={**self.o["a_admin"], "X-Filename": "bail.txt"})
        assert r.status_code == 409
        # Le même fichier peut exister dans une AUTRE organisation (aucune fuite d'existence).
        r = self.c.post("/api/org/documents", params={"title": "Bail"}, content=DOC_A.encode(),
                        headers={**self.o["b_admin"], "X-Filename": "bail.txt"})
        assert r.status_code == 201

    def test_roles_documents(self):
        ro = _invite_and_join(self.c, self.o["a_admin"], "ro@alpha.example.com", "read_only")
        assert self.c.get("/api/org/documents", headers=ro).status_code == 200
        r = self.c.post("/api/org/documents", params={"title": "x"}, content=b"texte fictif",
                        headers={**ro, "X-Filename": "x.txt"})
        assert r.status_code == 403
        assert self.c.delete(f"/api/org/documents/{self.doc_a['id']}",
                             headers=ro).status_code == 403

    def test_offre_sans_documents_prives(self):
        self.c.patch(f"/api/admin/organizations/{self.o['a']['id']}", headers=self.o["admin"],
                     json={"plan_code": "organization_research"})
        r = self.c.get("/api/org/documents", headers=self.o["a_admin"])
        assert r.status_code == 403 and "offre" in r.json()["detail"]

    def test_journal_import_telechargement(self):
        a = self.o["a_admin"]
        self.c.get(f"/api/org/documents/{self.doc_a['id']}/download", headers=a)
        actions = [x["action"] for x in self.c.get("/api/audit-logs", headers=a).json()]
        assert "import" in actions and "download" in actions

    # --- Moteur Droit ------------------------------------------------------
    def _law_engine(self):
        from app.engines.law_engine import LawEngine

        return LawEngine(provider=ScriptedProvider(*["réponse"] * 8),
                         embedder=FakeEmbedder(), reranker=False)

    def test_moteur_droit_documents_de_l_organisation_seulement(self):
        from app.engines.base import UserContext

        engine = self._law_engine()
        question = "Quel préavis pour la clause de résiliation du bail commercial Alpha ?"
        engine.answer(question, [], UserContext(user_id=1, organization_id=self.o["b"]["id"],
                                                include_org_documents=True))
        prompt_b = "\n".join(m["content"] for m in engine._provider.calls[0]) \
            if engine._provider.calls else ""
        assert "quatre-vingt-dix" not in prompt_b and "entrepôt Alpha" not in prompt_b

        engine = self._law_engine()
        engine.answer(question, [], UserContext(user_id=1, organization_id=self.o["a"]["id"],
                                                include_org_documents=True))
        prompt_a = "\n".join(m["content"] for m in engine._provider.calls[0])
        assert "quatre-vingt-dix" in prompt_a
        assert 'statut="internal"' in prompt_a and "DOCUMENT INTERNE" in prompt_a
        assert "pause déjeuner" not in prompt_a

    def test_moteur_droit_sans_option_aucun_document_prive(self):
        from app.engines.base import UserContext

        engine = self._law_engine()
        result = engine.answer("clause de résiliation du bail commercial Alpha", [],
                               UserContext(user_id=1, organization_id=self.o["a"]["id"]))
        assert not engine._provider.calls    # corpus public vide : aucune base
        assert "no_basis" in result.warnings

    def test_route_law_chat_avec_documents(self, monkeypatch):
        from app.engines import orchestrator as orch_module
        from app.engines.orchestrator import Orchestrator
        from app.engines.xeer_engine import XeerEngine

        orch = Orchestrator()
        orch.register(XeerEngine())
        orch.register(self._law_engine())
        monkeypatch.setattr(orch_module, "orchestrator", orch)
        monkeypatch.setattr("app.services.chat_flow.orchestrator", orch)
        monkeypatch.setattr("app.routers.engines.orchestrator", orch)
        q = {"question": "Quel préavis pour la clause de résiliation du bail commercial Alpha ?",
             "include_org_documents": True}
        r = self.c.post("/api/law/chat", headers=self.o["a_admin"], json=q)
        assert r.status_code == 200, r.text
        private = [s for s in r.json()["sources"] if s.get("organization_document_id")]
        assert private and all(s["organization_document_id"] == self.doc_a["id"]
                               for s in private)
        assert all(s["viewer"] is False for s in private)
        # B, même question : aucune source de A.
        r = self.c.post("/api/law/chat", headers=self.o["b_admin"], json=q)
        assert r.status_code == 200, r.text
        assert all(s.get("organization_document_id") in (None, self.doc_b["id"])
                   for s in r.json()["sources"])
        # Lecture seule : 403 ; compte sans organisation : 403.
        ro = _invite_and_join(self.c, self.o["a_admin"], "ro@alpha.example.com", "read_only")
        assert self.c.post("/api/law/chat", headers=ro, json=q).status_code == 403
        solo = _register(self.c, "solo@solo.example.com")
        assert self.c.post("/api/law/chat", headers=solo, json=q).status_code == 403
