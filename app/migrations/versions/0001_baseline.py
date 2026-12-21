"""Schéma de référence : les tables existant avant l'adoption d'Alembic.

Révision : 0001_baseline
Parente : aucune

Copie FIGÉE du schéma qui était joué au démarrage par `app/database.py`
(commit 07d532e). Une migration publiée ne se modifie plus : toute évolution
passe par une nouvelle révision.

Sur une base de production déjà peuplée, chaque instruction est un
`IF NOT EXISTS` : rien n'est recréé, aucune donnée n'est touchée, la base est
simplement marquée « 0001_baseline ».
"""
import re

from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user',
    plan TEXT NOT NULL DEFAULT 'free',
    plan_expires_at TEXT,
    org_name TEXT,
    custom_quota INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    question TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    provider TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL,
    plan TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reference TEXT NOT NULL UNIQUE,
    provider_reference TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources TEXT,
    feedback INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS org_leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    organization TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_user ON questions_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(user_id);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
"""


def statements(dialect: str) -> list[str]:
    sql = SCHEMA
    if dialect == "postgresql":
        sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    return [s.strip() for s in re.split(r";\s*\n", sql) if s.strip()]


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    for statement in statements(dialect):
        op.execute(statement)


def downgrade() -> None:
    # Volontairement vide : ces tables portent les comptes, paiements et
    # historiques de production, qui existaient avant Alembic. Revenir sous la
    # référence ne doit JAMAIS les supprimer ; seule la marque de version part.
    pass
