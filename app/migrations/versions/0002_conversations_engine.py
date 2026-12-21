"""Moteur de chaque conversation (xeer | law | comparison).

Révision : 0002_conversations_engine
Parente : 0001_baseline

Additive et rétrocompatible : les conversations existantes prennent la valeur
« xeer », et l'ancienne version de l'application (qui n'écrit pas cette
colonne) continue de fonctionner sur le nouveau schéma grâce à la valeur par
défaut. Un retour arrière par bascule de trafic reste donc possible sans
toucher à la base.

Sur PostgreSQL 11+, ajouter une colonne avec une valeur par défaut constante
ne réécrit pas la table : opération instantanée.
"""
import sqlalchemy as sa
from alembic import op

revision = "0002_conversations_engine"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("engine", sa.Text(), nullable=False, server_default="xeer"),
    )


def downgrade() -> None:
    # ALTER TABLE … DROP COLUMN natif (PostgreSQL, SQLite ≥ 3.35) : pas de
    # recréation de la table, donc aucun risque pour les messages liés.
    op.drop_column("conversations", "engine")
