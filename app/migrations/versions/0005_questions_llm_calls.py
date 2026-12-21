"""Poids de chaque question dans le quota (mode comparatif = 3 appels LLM).

Révision : 0005_questions_llm_calls
Parente : 0004_legal_library

Additive et rétrocompatible : colonne questions_log.llm_calls, valeur par
défaut 1. Toutes les lignes existantes valent 1, donc les quotas déjà
consommés sont inchangés. L'ancienne version de l'application (qui compte les
lignes et n'écrit pas la colonne) continue de fonctionner sur ce schéma ; elle
compterait simplement une question comparative pour 1.

Sur PostgreSQL 11+, ajouter une colonne avec une valeur par défaut constante
ne réécrit pas la table.
"""
import sqlalchemy as sa
from alembic import op

revision = "0005_questions_llm_calls"
down_revision = "0004_legal_library"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "questions_log",
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("questions_log", "llm_calls")
