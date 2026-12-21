"""Migrations de schéma (Alembic), pour PostgreSQL comme pour SQLite.

Le schéma n'est plus créé par un `CREATE TABLE IF NOT EXISTS` figé : chaque
évolution est une révision versionnée et réversible dans `app/migrations/versions`.
SQLAlchemy ne sert QU'À Alembic : le code métier garde son SQL brut et sa
couche d'accès (`app/database.py`).

Usage en ligne de commande (depuis la racine du dépôt) :

    alembic upgrade head          # applique les migrations en attente
    alembic downgrade -1          # annule la dernière
    alembic current               # révision appliquée

La base visée est celle de l'application (`DATABASE_URL`, sinon SQLite
`XEER_DATABASE_PATH`). Au démarrage, l'application applique elle-même les
migrations en attente (`database.init_db`), sauf si XEER_AUTO_MIGRATE=0.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config

from app import config

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def sqlalchemy_url(database_url: str | None = None, sqlite_path: str | None = None) -> str:
    """URL SQLAlchemy équivalente à la configuration de l'application.

    `postgres://` et `postgresql://` passent par le pilote psycopg 3, déjà
    utilisé par l'application. Les paramètres de requête (`?host=/cloudsql/…`
    sur Cloud Run) sont conservés tels quels.
    """
    url = config.DATABASE_URL if database_url is None else database_url
    if url:
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url
    path = config.DATABASE_PATH if sqlite_path is None else sqlite_path
    return f"sqlite:///{Path(path).resolve()}"


def alembic_config(url: str | None = None) -> Config:
    """Configuration Alembic construite en code : aucun alembic.ini requis en production."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # ConfigParser interprète « % » : un mot de passe qui en contient doit être doublé.
    cfg.set_main_option("sqlalchemy.url", (url or sqlalchemy_url()).replace("%", "%%"))
    return cfg


def upgrade(revision: str = "head", url: str | None = None) -> None:
    command.upgrade(alembic_config(url), revision)


def downgrade(revision: str, url: str | None = None) -> None:
    command.downgrade(alembic_config(url), revision)


def current_revision(url: str | None = None) -> str | None:
    """Révision appliquée à la base (None si aucune)."""
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine, pool

    engine = create_engine(url or sqlalchemy_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()


def head_revision() -> str:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()
