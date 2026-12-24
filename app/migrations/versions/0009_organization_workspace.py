"""Espace (préréglage) de chaque organisation (phase 9).

Révision : 0009_organization_workspace
Parente : 0008_generated_documents

Additive et rétrocompatible : colonne organizations.workspace, valeur par
défaut 'general' (aucun préréglage). Toutes les organisations existantes
gardent exactement le comportement actuel. L'ancienne version de l'application
ignore la colonne. Valeurs contrôlées par l'application (app/workspaces.py).

Downgrade : supprime la colonne (le choix d'espace est perdu, rien d'autre).
"""
import sqlalchemy as sa
from alembic import op

revision = "0009_organization_workspace"
down_revision = "0008_generated_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("organizations",
                  sa.Column("workspace", sa.Text(), nullable=False, server_default="general"))


def downgrade() -> None:
    # DROP COLUMN natif (PostgreSQL ; SQLite >= 3.35) : PAS de batch_alter_table,
    # qui recréerait la table sur SQLite en perdant ses contraintes CHECK
    # anonymes (statut, quota) posées par 0006.
    op.execute("ALTER TABLE organizations DROP COLUMN workspace")
