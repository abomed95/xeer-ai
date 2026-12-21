"""Accès base de données : PostgreSQL en production, SQLite en local.

Quand `DATABASE_URL` est défini (base managée DigitalOcean, Heroku…), les
données sont stockées dans PostgreSQL et **survivent aux redéploiements**.
Sinon, on retombe sur un fichier SQLite, pratique en développement.

Une fine couche de compatibilité (`_translate`) permet à tout le code métier de
rester écrit en SQL « SQLite » (placeholders `?`, `INSERT OR IGNORE`,
`cursor.lastrowid`) tout en s'exécutant tel quel sur PostgreSQL.
"""
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from app import config

# PostgreSQL dès qu'une URL de connexion est fournie.
IS_POSTGRES = config.DATABASE_URL.startswith(("postgres://", "postgresql://"))

# Le schéma est désormais géré par Alembic : voir app/migrate.py et
# app/migrations/versions/ (0001_baseline reprend à l'identique l'ancien
# CREATE TABLE IF NOT EXISTS qui vivait ici).


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def current_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


# --------------------------------------------------------------------------
# Compatibilité PostgreSQL
# --------------------------------------------------------------------------

_INSERT_RE = re.compile(r"^\s*INSERT\s", re.IGNORECASE)
_INSERT_OR_IGNORE_RE = re.compile(r"INSERT\s+OR\s+IGNORE\s+INTO", re.IGNORECASE)


def _translate(sql: str) -> tuple[str, bool]:
    """Adapte une requête SQLite à PostgreSQL.

    Renvoie `(sql_traduit, returning_id)` où `returning_id` indique qu'un
    `RETURNING id` a été ajouté pour émuler `cursor.lastrowid`.
    """
    ignore_conflict = bool(_INSERT_OR_IGNORE_RE.search(sql))
    if ignore_conflict:
        sql = _INSERT_OR_IGNORE_RE.sub("INSERT INTO", sql)

    sql = sql.replace("?", "%s")

    returning = False
    if _INSERT_RE.match(sql):
        if ignore_conflict:
            sql += " ON CONFLICT DO NOTHING"
        if "RETURNING" not in sql.upper():
            sql += " RETURNING id"
            returning = True
    return sql, returning


class _PgCursor:
    """Expose l'interface d'un curseur sqlite3 (fetchone/fetchall/lastrowid)."""

    def __init__(self, cursor, pending_row=None, lastrowid=None):
        self._cursor = cursor
        self._pending_row = pending_row
        self._pending_consumed = False
        self.lastrowid = lastrowid

    def fetchone(self):
        # Une ligne déjà lue via RETURNING est restituée une seule fois.
        if self._pending_row is not None and not self._pending_consumed:
            self._pending_consumed = True
            return self._pending_row
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount


class _PgConnection:
    """Expose l'interface d'une connexion sqlite3, traduction SQL incluse."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql: str, params=()):
        translated, returning = _translate(sql)
        cursor = self._connection.cursor()
        cursor.execute(translated, params)

        pending_row = None
        lastrowid = None
        if returning:
            pending_row = cursor.fetchone()
            if pending_row is not None:
                lastrowid = pending_row.get("id")
        return _PgCursor(cursor, pending_row, lastrowid)


# --------------------------------------------------------------------------
# Pool de connexions PostgreSQL
# --------------------------------------------------------------------------
# Ouvrir une connexion (TCP + TLS + authentification) à chaque appel coûtait
# plusieurs dizaines de millisecondes, et une seule question en ouvrait une
# huitaine. Le pool les réutilise et borne leur nombre.

log = logging.getLogger("xeer.database")
_pool = None
_pool_lock = threading.Lock()
_pool_unavailable = False


def _get_pool():
    """Pool partagé, créé au premier usage. None si psycopg_pool est absent."""
    global _pool, _pool_unavailable
    if _pool is not None or _pool_unavailable:
        return _pool
    with _pool_lock:
        if _pool is None and not _pool_unavailable:
            try:
                from psycopg.rows import dict_row
                from psycopg_pool import ConnectionPool
            except ImportError:
                # Installation sans le paquet « pool » : on garde l'ancien
                # comportement (une connexion par appel) plutôt que d'échouer.
                _pool_unavailable = True
                log.warning("psycopg_pool absent : connexions PostgreSQL non mutualisées")
                return None
            _pool = ConnectionPool(
                config.DATABASE_URL,
                min_size=1,
                max_size=config.DB_POOL_SIZE,
                kwargs={"row_factory": dict_row},
                # Une connexion coupée par la base est remplacée, pas servie.
                check=ConnectionPool.check_connection,
                open=True,
            )
    return _pool


def close_pool() -> None:
    """Ferme le pool à l'arrêt de l'application."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def get_db():
    if IS_POSTGRES:
        pool = _get_pool()
        if pool is not None:
            # Le pool valide (commit) ou annule (rollback) selon l'issue du bloc.
            with pool.connection() as conn:
                yield _PgConnection(conn)
            return

        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(config.DATABASE_URL, row_factory=dict_row)
        try:
            yield _PgConnection(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(config.DATABASE_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db():
    """Applique les migrations en attente (Alembic) sur la base configurée.

    Sur une base existante créée avant Alembic, la révision de référence ne
    recrée rien (IF NOT EXISTS) : elle marque seulement la version. Désactivable
    par XEER_AUTO_MIGRATE=0, pour appliquer les migrations à la main
    (`alembic upgrade head`) avant de déployer.
    """
    if not config.AUTO_MIGRATE:
        return
    from app import migrate

    migrate.upgrade("head")


def backend_name() -> str:
    """Nom du moteur utilisé — exposé par /api/health pour le diagnostic."""
    return "postgresql" if IS_POSTGRES else "sqlite"


def row_to_dict(row) -> dict | None:
    return dict(row) if row is not None else None
