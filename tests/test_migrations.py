"""Migrations Alembic : montée, descente, et reprise d'une base d'avant Alembic.

Chaque test travaille sur sa propre base SQLite temporaire. Pour vérifier les
mêmes scénarios sur PostgreSQL, définir XEER_TEST_PG_URL vers une base JETABLE :
elle est vidée.
"""
import importlib.util
import os
import sqlite3
from pathlib import Path

import pytest

from app import migrate

BASELINE = Path(migrate.MIGRATIONS_DIR, "versions", "0001_baseline.py")


def _baseline_module():
    spec = importlib.util.spec_from_file_location("baseline", BASELINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sqlite_url(tmp_path):
    return f"sqlite:///{tmp_path / 'migration.db'}", tmp_path / "migration.db"


def _columns(db_path, table):
    with sqlite3.connect(db_path) as conn:
        return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]


def _seed(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO users (id, email, password_hash, created_at) "
                     "VALUES (1, 'a@b.c', 'x', '2026-01-01')")
        conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
                     "VALUES ('c1', 1, 't', '2026-01-01', '2026-01-01')")
        conn.execute("INSERT INTO messages (conversation_id, role, content, created_at) "
                     "VALUES ('c1', 'user', 'bonjour', '2026-01-01')")
        conn.execute("INSERT INTO payments (user_id, provider, amount_usd, plan, reference, "
                     "created_at) VALUES (1, 'waafi', 10, 'premium', 'R1', '2026-01-01')")


def _counts(db_path):
    with sqlite3.connect(db_path) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("users", "conversations", "messages", "payments")}


HEAD = "0013_email_notifications"


def _tables(db_path):
    with sqlite3.connect(db_path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_tete_unique():
    assert migrate.head_revision() == HEAD


def test_base_vierge_jusqu_a_la_tete(sqlite_url):
    url, path = sqlite_url
    migrate.upgrade("head", url=url)
    assert migrate.current_revision(url) == HEAD
    assert "engine" in _columns(path, "conversations")
    # 0003 et 0004 (corpus djibouti_law) ne concernent que PostgreSQL : rien sur SQLite.
    assert not {t for t in _tables(path) if t.startswith(("legal_", "document_validations"))}


def test_descente_et_remontee_sans_perte(sqlite_url):
    url, path = sqlite_url
    migrate.upgrade("head", url=url)
    _seed(path)

    migrate.downgrade("0001_baseline", url=url)
    assert "engine" not in _columns(path, "conversations")
    assert _counts(path) == {"users": 1, "conversations": 1, "messages": 1, "payments": 1}

    migrate.upgrade("head", url=url)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT engine FROM conversations").fetchone()[0] == "xeer"
    assert _counts(path)["messages"] == 1


def test_descente_sous_la_reference_ne_supprime_rien(sqlite_url):
    """La référence protège les données de production : on ne la défait jamais."""
    url, path = sqlite_url
    migrate.upgrade("head", url=url)
    _seed(path)
    migrate.downgrade("base", url=url)
    assert migrate.current_revision(url) is None
    assert _counts(path) == {"users": 1, "conversations": 1, "messages": 1, "payments": 1}


def test_reprise_d_une_base_d_avant_alembic(sqlite_url):
    """Cas de la production : tables créées par l'ancien init_db, sans version."""
    url, path = sqlite_url
    with sqlite3.connect(path) as conn:
        for statement in _baseline_module().statements("sqlite"):
            conn.execute(statement)
    _seed(path)
    assert migrate.current_revision(url) is None

    migrate.upgrade("head", url=url)
    assert migrate.current_revision(url) == HEAD
    assert _counts(path) == {"users": 1, "conversations": 1, "messages": 1, "payments": 1}
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT engine FROM conversations WHERE id='c1'").fetchone()[0] == "xeer"


def test_0005_poids_des_questions(sqlite_url):
    """0005 : llm_calls vaut 1 pour l'existant ; downgrade sans perte de lignes."""
    url, path = sqlite_url
    migrate.upgrade("0004_legal_library", url=url)
    _seed(path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO questions_log (user_id, question, created_at) "
                     "VALUES (1, 'q', '2026-01-01')")
    migrate.upgrade("head", url=url)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT llm_calls FROM questions_log").fetchone()[0] == 1
        # Requête exacte de l'ancien log_question : toujours valide.
        conn.execute("INSERT INTO questions_log (user_id, question, created_at) "
                     "VALUES (1, 'q2', '2026-01-02')")
        conn.execute("INSERT INTO questions_log (user_id, question, created_at, llm_calls) "
                     "VALUES (1, 'q3', '2026-01-03', 3)")
        assert conn.execute("SELECT SUM(llm_calls) FROM questions_log").fetchone()[0] == 5
    migrate.downgrade("0004_legal_library", url=url)
    assert "llm_calls" not in _columns(path, "questions_log")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM questions_log").fetchone()[0] == 3
    migrate.upgrade("head", url=url)
    assert migrate.current_revision(url) == HEAD


def test_ancien_code_compatible_avec_le_nouveau_schema(sqlite_url):
    """L'ancienne révision (sans colonne engine) peut encore écrire : rollback par trafic sûr."""
    url, path = sqlite_url
    migrate.upgrade("head", url=url)
    _seed(path)
    with sqlite3.connect(path) as conn:
        # Requête exacte de l'ancien conversations.create_conversation.
        conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
                     "VALUES ('c2', 1, 't', '2026-01-02', '2026-01-02')")
        assert conn.execute("SELECT engine FROM conversations WHERE id='c2'").fetchone()[0] == "xeer"


def test_url_postgresql_convertie_pour_psycopg():
    url = "postgresql://u:p@/xeer?host=/cloudsql/proj:europe-west1:xeer-pg"
    assert migrate.sqlalchemy_url(database_url=url) == (
        "postgresql+psycopg://u:p@/xeer?host=/cloudsql/proj:europe-west1:xeer-pg")
    assert migrate.sqlalchemy_url(database_url="postgres://u:p@h/db").startswith(
        "postgresql+psycopg://")


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_montee_descente():
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    # Remise à zéro table par table : DROP SCHEMA emporterait aussi l'extension
    # « vector », que le rôle de test (comme xeer_rt en production) ne peut pas
    # recréer.
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    try:
        migrate.upgrade("head", url=url)
        insp = inspect(engine)
        assert "engine" in [c["name"] for c in insp.get_columns("conversations")]
        law_tables = {"legal_documents", "legal_document_versions", "legal_articles",
                      "document_validations"}
        assert law_tables <= set(insp.get_table_names())
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users (email, password_hash, created_at) "
                              "VALUES ('a@b.c', 'x', '2026-01-01')"))
            doc = conn.execute(text("INSERT INTO legal_documents (document_id, title, document_type) "
                                    "VALUES ('d', 'Doc', 'code') RETURNING id")).scalar()
            ver = conn.execute(text(
                "INSERT INTO legal_document_versions (document_id, source_file, checksum, file_size) "
                "VALUES (:d, 'f', 'c', 1) RETURNING id"), {"d": doc}).scalar()
            conn.execute(text(
                "INSERT INTO legal_articles (version_id, document_id, position, breadcrumb, text, "
                "indexed_text, checksum, embedding) VALUES (:v, :d, 0, 'b', 't', "
                "'congé annuel payé', 'c', '[1,0,0]')"), {"v": ver, "d": doc})
            row = conn.execute(text(
                "SELECT legal_status, validation_status, tsv @@ to_tsquery('french', 'congés') "
                "FROM legal_articles")).one()
            assert tuple(row) == ("to_verify", "draft", True)

        migrate.downgrade("0002_conversations_engine", url=url)
        engine.dispose()
        insp = inspect(engine)
        assert not law_tables & set(insp.get_table_names())
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM users")).scalar() == 1
        migrate.downgrade("0001_baseline", url=url)
        engine.dispose()
        cols = [c["name"] for c in inspect(engine).get_columns("conversations")]
        assert "engine" not in cols
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0004_bibliotheque():
    """0004 : tables et colonnes nouvelles ; downgrade sans perte d'historique."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    new_tables = {"legal_files", "legal_ingestion_jobs", "legal_amendments"}
    try:
        migrate.upgrade("head", url=url)
        insp = inspect(engine)
        assert new_tables <= set(insp.get_table_names())
        assert {"injection_flags", "injection_reviewed_by", "injection_reviewed_at"} <= {
            c["name"] for c in insp.get_columns("legal_articles")}
        with engine.begin() as conn:
            doc = conn.execute(text("INSERT INTO legal_documents (document_id, title, "
                                    "document_type) VALUES ('d', 'Doc', 'code') RETURNING id")
                               ).scalar()
            # Action nouvelle (0004) acceptée…
            conn.execute(text("INSERT INTO document_validations (document_id, action, actor) "
                              "VALUES (:d, 'amend', 'a@b.c')"), {"d": doc})
            conn.execute(text("INSERT INTO legal_ingestion_jobs (document_id, original_filename, "
                              "checksum, file_size, created_by) VALUES ('d', 'f.pdf', 'c', 1, "
                              "'a@b.c')"))
            assert conn.execute(text("SELECT status FROM legal_ingestion_jobs")).scalar() == "queued"
        with pytest.raises(Exception), engine.begin() as conn:
            conn.execute(text("INSERT INTO document_validations (document_id, action, actor) "
                              "VALUES (:d, 'inconnue', 'a@b.c')"), {"d": doc})

        migrate.downgrade("0003_law_corpus", url=url)
        engine.dispose()
        insp = inspect(engine)
        assert not new_tables & set(insp.get_table_names())
        assert "injection_flags" not in {c["name"] for c in insp.get_columns("legal_articles")}
        with engine.begin() as conn:
            # …et conservée après le downgrade (CHECK remis en NOT VALID).
            assert conn.execute(text("SELECT count(*) FROM document_validations "
                                     "WHERE action = 'amend'")).scalar() == 1
        with pytest.raises(Exception), engine.begin() as conn:
            conn.execute(text("INSERT INTO document_validations (document_id, action, actor) "
                              "VALUES (:d, 'amend', 'a@b.c')"), {"d": doc})
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()



def test_0006_organisations_reprise_de_l_existant(sqlite_url):
    """0006 : une organisation par org_name existant (plan organization), INSERT seulement ;
    users inchangé ; downgrade sans toucher aux comptes."""
    url, path = sqlite_url
    migrate.upgrade("0005_questions_llm_calls", url=url)
    with sqlite3.connect(path) as conn:
        rows = [(1, "a@x.dj", "organization", "Cabinet Alpha", 500),
                (2, "b@x.dj", "organization", "  cabinet alpha ", None),
                (3, "c@x.dj", "organization", "Beta", None),
                (4, "d@x.dj", "free", "Gamma", None),          # pas au plan organization
                (5, "e@x.dj", "organization", None, None)]      # sans libellé
        for uid, email, plan, org, quota in rows:
            conn.execute("INSERT INTO users (id, email, password_hash, plan, org_name, "
                         "custom_quota, created_at) VALUES (?, ?, 'x', ?, ?, ?, '2026-01-01')",
                         (uid, email, plan, org, quota))
        before = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
    migrate.upgrade("head", url=url)
    with sqlite3.connect(path) as conn:
        orgs = conn.execute("SELECT name, slug, plan_code, monthly_quota FROM organizations "
                            "ORDER BY id").fetchall()
        assert orgs == [("Cabinet Alpha", "cabinet-alpha", "organization", None),
                        ("Beta", "beta", "organization", None)]
        members = conn.execute("SELECT user_id, role FROM organization_members ORDER BY "
                               "user_id").fetchall()
        assert members == [(1, "member"), (2, "member"), (3, "member")]
        # Aucun compte réécrit (org_name, custom_quota, plan, rôle inchangés).
        assert conn.execute("SELECT * FROM users ORDER BY id").fetchall() == before
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO organization_members (organization_id, user_id, role, "
                         "created_at) VALUES (1, 4, 'chef', '2026-01-01')")
    assert {"organizations", "organization_members", "organization_invitations",
            "audit_logs"} <= _tables(path)
    migrate.downgrade("0005_questions_llm_calls", url=url)
    assert not {"organizations", "organization_members", "organization_invitations",
                "audit_logs"} & _tables(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT * FROM users ORDER BY id").fetchall() == before
    migrate.upgrade("head", url=url)
    assert migrate.current_revision(url) == HEAD


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0006_rls_documents_prives():
    """0006 : RLS activée ET forcée ; sans contexte d'organisation, rien n'est visible
    ni insérable ; avec contexte, seulement l'organisation posée."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    tables = {"org_documents", "org_files", "document_chunks"}
    try:
        migrate.upgrade("head", url=url)
        with engine.begin() as conn:
            rls = dict(conn.execute(text(
                "SELECT relname, relrowsecurity AND relforcerowsecurity FROM pg_class "
                "WHERE relname IN ('org_documents', 'org_files', 'document_chunks')")).all())
            assert rls == {t: True for t in tables}
            a = conn.execute(text("INSERT INTO organizations (name, slug, created_at) "
                                  "VALUES ('A', 'a', 'x') RETURNING id")).scalar()
            b = conn.execute(text("INSERT INTO organizations (name, slug, created_at) "
                                  "VALUES ('B', 'b', 'x') RETURNING id")).scalar()

        def insert_doc(conn, org, key):
            return conn.execute(text(
                "INSERT INTO org_documents (organization_id, title, original_filename, "
                "file_format, checksum, storage_key, size, uploaded_by) VALUES "
                "(:o, 't', 'f.txt', 'txt', :k, :k, 1, 'x') RETURNING id"), {"o": org, "k": key}
            ).scalar()

        # Sans contexte : insertion refusée.
        with pytest.raises(Exception), engine.begin() as conn:
            insert_doc(conn, a, "k0")
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.current_org', :o, true)"), {"o": str(a)})
            insert_doc(conn, a, "ka")
            # Contexte A : écrire pour B est refusé (WITH CHECK).
            with pytest.raises(Exception), conn.begin_nested():
                insert_doc(conn, b, "kb")
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.current_org', :o, true)"), {"o": str(b)})
            insert_doc(conn, b, "kb")
            assert conn.execute(text("SELECT storage_key FROM org_documents")).scalars().all() \
                == ["kb"]
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM org_documents")).scalar() == 0
        migrate.downgrade("0005_questions_llm_calls", url=url)
        engine.dispose()
        assert not (tables | {"organizations", "audit_logs"}) & set(
            inspect(engine).get_table_names())
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0007_analyses_de_contrats():
    """0007 : table contract_analyses sous RLS forcée ; downgrade sans toucher à 0006."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    try:
        migrate.upgrade("head", url=url)
        with engine.begin() as conn:
            assert conn.execute(text(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                "WHERE relname = 'contract_analyses'")).scalar() is True
            org = conn.execute(text("INSERT INTO organizations (name, slug, created_at) "
                                    "VALUES ('A', 'a', 'x') RETURNING id")).scalar()
            conn.execute(text("SELECT set_config('app.current_org', :o, true)"), {"o": str(org)})
            doc = conn.execute(text(
                "INSERT INTO org_documents (organization_id, title, original_filename, "
                "file_format, checksum, storage_key, size, uploaded_by) VALUES "
                "(:o, 't', 'f.txt', 'txt', 'c', 'k', 1, 'x') RETURNING id"), {"o": org}).scalar()
            conn.execute(text(
                "INSERT INTO contract_analyses (organization_id, document_id, status, result, "
                "created_by) VALUES (:o, :d, 'done', '{}'::jsonb, 'x')"), {"o": org, "d": doc})
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM contract_analyses")).scalar() == 0
        migrate.downgrade("0006_organizations", url=url)
        engine.dispose()
        tables = set(inspect(engine).get_table_names())
        assert "contract_analyses" not in tables and "org_documents" in tables
        assert "generated_documents" not in tables
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0008_projets_generes():
    """0008 : generated_documents sous RLS forcée ; downgrade vers 0007 sans autre effet."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    try:
        migrate.upgrade("head", url=url)
        with engine.begin() as conn:
            assert conn.execute(text(
                "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class "
                "WHERE relname = 'generated_documents'")).scalar() is True
            org = conn.execute(text("INSERT INTO organizations (name, slug, created_at) "
                                    "VALUES ('A', 'a', 'x') RETURNING id")).scalar()
            conn.execute(text("SELECT set_config('app.current_org', :o, true)"), {"o": str(org)})
            conn.execute(text(
                "INSERT INTO generated_documents (organization_id, doc_type, title, content, "
                "created_by) VALUES (:o, 'note', 't', '{}'::jsonb, 'x')"), {"o": org})
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM generated_documents")).scalar() == 0
            bad = conn.begin_nested()
            try:
                conn.execute(text("SELECT set_config('app.current_org', :o, true)"),
                             {"o": str(org)})
                conn.execute(text(
                    "INSERT INTO generated_documents (organization_id, doc_type, title, content, "
                    "created_by) VALUES (:o, 'memo', 't', '{}'::jsonb, 'x')"), {"o": org})
                raise AssertionError("type de document hors liste accepté")
            except Exception as exc:  # noqa: BLE001
                bad.rollback()
                assert "check" in str(exc).lower()
        migrate.downgrade("0007_contract_analyses", url=url)
        engine.dispose()
        tables = set(inspect(engine).get_table_names())
        assert "generated_documents" not in tables and "contract_analyses" in tables
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


def test_0009_espace_des_organisations(tmp_path):
    """0009 : colonne organizations.workspace = 'general' pour l'existant ; downgrade propre."""
    from sqlalchemy import create_engine, inspect, text

    url = f"sqlite:///{tmp_path / 'ws.db'}"
    migrate.upgrade("0008_generated_documents", url=url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (name, slug, created_at) "
                          "VALUES ('Existante', 'existante', 'x')"))
    migrate.upgrade("head", url=url)
    with engine.begin() as conn:
        assert conn.execute(text("SELECT workspace FROM organizations")).scalar() == "general"
    migrate.downgrade("0008_generated_documents", url=url)
    engine.dispose()
    cols = {c["name"] for c in inspect(engine).get_columns("organizations")}
    assert "workspace" not in cols and "plan_code" in cols
    # Les contraintes CHECK de 0006 survivent au downgrade.
    with engine.begin() as conn:
        ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'organizations'"
                                )).scalar()
    assert "CHECK (status IN ('active', 'suspended'))" in ddl and "monthly_quota > 0" in ddl
    with engine.begin() as conn:
        assert conn.execute(text("SELECT name FROM organizations")).scalar() == "Existante"
    engine.dispose()


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0010_veille_reglementaire():
    """0010 : suivis et alertes (dédoublonnage) ; downgrade vers 0009 sans autre effet."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    try:
        migrate.upgrade("head", url=url)
        with engine.begin() as conn:
            user = conn.execute(text(
                "INSERT INTO users (email, password_hash, created_at) "
                "VALUES ('u@x.example.com', 'h', 'x') RETURNING id")).scalar()
            doc = conn.execute(text(
                "INSERT INTO legal_documents (document_id, title, document_type) "
                "VALUES ('d', 'D', 'loi') RETURNING id")).scalar()
            follow = conn.execute(text(
                "INSERT INTO legal_article_follows (user_id, document_id, article_number) "
                "VALUES (:u, :d, '2') RETURNING id"), {"u": user, "d": doc}).scalar()
            insert = text(
                "INSERT INTO regulatory_alerts (follow_id, user_id, kind, document_id, "
                "article_number, event_key) VALUES (:f, :u, 'modified', :d, '2', 'publish:1') "
                "ON CONFLICT (follow_id, event_key) DO NOTHING")
            params = {"f": follow, "u": user, "d": doc}
            assert conn.execute(insert, params).rowcount == 1
            assert conn.execute(insert, params).rowcount == 0      # dédoublonnée
            doc_follow = text("INSERT INTO legal_article_follows (user_id, document_id, scope) "
                              "VALUES (:u, :d, 'document')")
            conn.execute(doc_follow, {"u": user, "d": doc})
            for sql, word in ((doc_follow, "unique"),
                              (text("INSERT INTO legal_article_follows (user_id, document_id) "
                                    "VALUES (:u, :d)"), "check")):
                bad = conn.begin_nested()
                try:
                    conn.execute(sql, {"u": user, "d": doc})
                    raise AssertionError("suivi invalide accepté")
                except Exception as exc:  # noqa: BLE001
                    bad.rollback()
                    assert word in str(exc).lower()
        migrate.downgrade("0009_organization_workspace", url=url)
        engine.dispose()
        tables = set(inspect(engine).get_table_names())
        assert not {"legal_article_follows", "regulatory_alerts"} & tables
        assert {"legal_documents", "legal_amendments", "organizations"} <= tables
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0011_campagnes_de_corpus():
    """0011 : plan de corpus et évaluations ; downgrade vers 0010 sans autre effet."""
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    try:
        migrate.upgrade("head", url=url)
        with engine.begin() as conn:
            doc = conn.execute(text(
                "INSERT INTO legal_documents (document_id, title, document_type) "
                "VALUES ('d', 'D', 'loi') RETURNING id")).scalar()
            target = conn.execute(text(
                "INSERT INTO legal_corpus_targets (campaign, title, document_id, created_by) "
                "VALUES ('fiscal', 'Texte', :d, 'x') RETURNING id"), {"d": doc}).scalar()
            conn.execute(text(
                "INSERT INTO legal_domain_eval_runs (campaign, created_by, k, only_validated, "
                "eval_sha256, questions, metrics, corpus) VALUES ('fiscal', 'x', 5, true, 's', "
                "1, '{}'::jsonb, '{}'::jsonb)"))
            for sql in ("INSERT INTO legal_corpus_targets (campaign, title, created_by) "
                        "VALUES ('ohada', 'T', 'x')",
                        "INSERT INTO legal_corpus_targets (campaign, title, created_by) "
                        "VALUES ('fiscal', '  ', 'x')",
                        "INSERT INTO legal_corpus_targets (campaign, title, status, created_by) "
                        "VALUES ('fiscal', 'T', 'published', 'x')"):
                bad = conn.begin_nested()
                try:
                    conn.execute(text(sql))
                    raise AssertionError("valeur invalide acceptée")
                except Exception as exc:  # noqa: BLE001
                    bad.rollback()
                    assert "check" in str(exc).lower()
            # Supprimer le document ne supprime pas la cible du plan de corpus.
            conn.execute(text("DELETE FROM legal_documents WHERE id = :d"), {"d": doc})
            assert conn.execute(text("SELECT document_id FROM legal_corpus_targets "
                                     "WHERE id = :t"), {"t": target}).scalar() is None
        migrate.downgrade("0010_regulatory_watch", url=url)
        engine.dispose()
        tables = set(inspect(engine).get_table_names())
        assert not {"legal_corpus_targets", "legal_domain_eval_runs"} & tables
        assert {"legal_documents", "legal_article_follows", "regulatory_alerts"} <= tables
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


def _check_0012(url):
    from sqlalchemy import create_engine, inspect, text

    migrate.upgrade("0011_corpus_campaigns", url=url)
    engine = create_engine(url)
    try:
        before = set(inspect(engine).get_table_names())
        migrate.upgrade("head", url=url)
        engine.dispose()
        assert {"llm_usage_events", "llm_pricing"} <= set(inspect(engine).get_table_names())
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO llm_usage_events (created_at, engine, provider, model) "
                              "VALUES ('2026-12-25', 'law', 'vllm', 'm')"))
            assert conn.execute(text("SELECT status, fallback_used FROM llm_usage_events")
                                ).one() == ("ok", 0)
            for sql in ("INSERT INTO llm_usage_events (created_at, engine, provider, model, "
                        "status) VALUES ('d', 'law', 'p', 'm', 'facturé')",
                        "INSERT INTO llm_pricing (provider, model, currency, valid_from, "
                        "created_by, created_at) VALUES ('p', 'm', 'USD', 'd', 'x', 'x')",
                        "INSERT INTO llm_pricing (provider, model, currency, per_call, valid_from, "
                        "created_by, created_at) VALUES ('p', 'm', 'USD', -1, 'd', 'x', 'x')"):
                bad = conn.begin_nested()
                try:
                    conn.execute(text(sql))
                    raise AssertionError("valeur invalide acceptée")
                except Exception as exc:  # noqa: BLE001
                    bad.rollback()
                    assert "check" in str(exc).lower()
        migrate.downgrade("0011_corpus_campaigns", url=url)
        engine.dispose()
        assert set(inspect(engine).get_table_names()) == before
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


def test_0012_suivi_des_appels_llm(tmp_path):
    """0012 : deux tables nouvelles, contraintes CHECK, downgrade sans autre effet."""
    _check_0012(f"sqlite:///{tmp_path / 'usage.db'}")


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0012_suivi_des_appels_llm():
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    engine.dispose()
    _check_0012(url)


def _check_0013(url):
    from sqlalchemy import create_engine, inspect, text

    migrate.upgrade("0012_llm_usage", url=url)
    engine = create_engine(url)
    try:
        before = set(inspect(engine).get_table_names())
        migrate.upgrade("head", url=url)
        engine.dispose()
        assert {"email_outbox", "user_notification_settings"} <= set(
            inspect(engine).get_table_names())
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO email_outbox (created_at, template, to_email, subject, "
                              "body_text) VALUES ('2026-12-25', 'test', 'a@b.dj', 's', 'b')"))
            assert conn.execute(text("SELECT status, attempts, body_stored FROM email_outbox")
                                ).one() == ("pending", 0, 1)
            conn.execute(text("INSERT INTO user_notification_settings (user_id, updated_at) "
                              "VALUES (1, 'x')"))
            assert conn.execute(text("SELECT watch_email FROM user_notification_settings")
                                ).scalar() == 0          # consentement : désactivé par défaut
            bad = conn.begin_nested()
            try:
                conn.execute(text("INSERT INTO email_outbox (created_at, template, to_email, "
                                  "subject, body_text, status) VALUES ('d','t','a','s','b','lu')"))
                raise AssertionError("statut invalide accepté")
            except Exception as exc:  # noqa: BLE001
                bad.rollback()
                assert "check" in str(exc).lower()
        migrate.downgrade("0012_llm_usage", url=url)
        engine.dispose()
        assert set(inspect(engine).get_table_names()) == before
        migrate.upgrade("head", url=url)
        assert migrate.current_revision(url) == HEAD
    finally:
        engine.dispose()


def test_0013_notifications_email(tmp_path):
    """0013 : file d'envoi et préférences, additives ; downgrade sans autre effet."""
    _check_0013(f"sqlite:///{tmp_path / 'email.db'}")


@pytest.mark.skipif(not os.environ.get("XEER_TEST_PG_URL"),
                    reason="XEER_TEST_PG_URL non défini (base PostgreSQL jetable)")
def test_postgresql_0013_notifications_email():
    from sqlalchemy import create_engine, inspect, text

    url = migrate.sqlalchemy_url(database_url=os.environ["XEER_TEST_PG_URL"])
    engine = create_engine(url)
    with engine.begin() as conn:
        for table in inspect(conn).get_table_names():
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    engine.dispose()
    _check_0013(url)
