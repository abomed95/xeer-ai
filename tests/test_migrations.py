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


HEAD = "0005_questions_llm_calls"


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

