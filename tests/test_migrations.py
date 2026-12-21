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


def test_tete_unique():
    assert migrate.head_revision() == "0002_conversations_engine"


def test_base_vierge_jusqu_a_la_tete(sqlite_url):
    url, path = sqlite_url
    migrate.upgrade("head", url=url)
    assert migrate.current_revision(url) == "0002_conversations_engine"
    assert "engine" in _columns(path, "conversations")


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
    assert migrate.current_revision(url) == "0002_conversations_engine"
    assert _counts(path) == {"users": 1, "conversations": 1, "messages": 1, "payments": 1}
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT engine FROM conversations WHERE id='c1'").fetchone()[0] == "xeer"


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
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    try:
        migrate.upgrade("head", url=url)
        cols = [c["name"] for c in inspect(engine).get_columns("conversations")]
        assert "engine" in cols
        migrate.downgrade("0001_baseline", url=url)
        engine.dispose()
        cols = [c["name"] for c in inspect(engine).get_columns("conversations")]
        assert "engine" not in cols
        migrate.upgrade("head", url=url)
    finally:
        engine.dispose()
