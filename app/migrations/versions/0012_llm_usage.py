"""Suivi des appels LLM (phase 16) : journal d'usage et tarifs saisis.

Révision : 0012_llm_usage
Parente : 0011_corpus_campaigns

Additive : deux tables NOUVELLES, sur SQLite comme sur PostgreSQL (comme
questions_log, dont elles complètent la lecture) :
  - llm_usage_events : un appel LLM = une ligne (moteur, fournisseur, modèle,
    jetons quand le fournisseur les donne, durée, statut). JAMAIS le texte de la
    question ni de la réponse. user_id / organization_id sans clé étrangère : la
    suppression d'un compte ou d'une organisation ne doit pas dépendre du journal ;
  - llm_pricing : tarifs SAISIS par un super_admin (aucun tarif pré-rempli).
    Historique : une ligne par changement, jamais modifiée ni supprimée ;
    le tarif d'un appel est celui en vigueur à sa date.

Aucune table existante n'est modifiée. Downgrade : supprime les deux tables.
"""
import sqlalchemy as sa
from alembic import op

revision = "0012_llm_usage"
down_revision = "0011_corpus_campaigns"
branch_labels = None
depends_on = None

STATUSES = ("ok", "error", "unavailable")


def upgrade() -> None:
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        "llm_usage_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("engine", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="ok"),
        sa.Column("fallback_used", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint(f"status IN ({statuses})", name="ck_llm_usage_status"),
        sa.CheckConstraint("prompt_tokens IS NULL OR prompt_tokens >= 0",
                           name="ck_llm_usage_prompt"),
        sa.CheckConstraint("completion_tokens IS NULL OR completion_tokens >= 0",
                           name="ck_llm_usage_completion"),
    )
    op.create_index("ix_llm_usage_created", "llm_usage_events", ["created_at"])
    op.create_index("ix_llm_usage_org", "llm_usage_events", ["organization_id", "created_at"])
    op.create_table(
        "llm_pricing",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("input_per_million", sa.Float(), nullable=True),
        sa.Column("output_per_million", sa.Float(), nullable=True),
        sa.Column("per_call", sa.Float(), nullable=True),
        sa.Column("valid_from", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("input_per_million IS NULL OR input_per_million >= 0",
                           name="ck_llm_pricing_input"),
        sa.CheckConstraint("output_per_million IS NULL OR output_per_million >= 0",
                           name="ck_llm_pricing_output"),
        sa.CheckConstraint("per_call IS NULL OR per_call >= 0", name="ck_llm_pricing_call"),
        sa.CheckConstraint("input_per_million IS NOT NULL OR output_per_million IS NOT NULL "
                           "OR per_call IS NOT NULL", name="ck_llm_pricing_some_price"),
    )
    op.create_index("ix_llm_pricing_model", "llm_pricing", ["provider", "model", "valid_from"])


def downgrade() -> None:
    op.drop_index("ix_llm_pricing_model", table_name="llm_pricing")
    op.drop_table("llm_pricing")
    op.drop_index("ix_llm_usage_org", table_name="llm_usage_events")
    op.drop_index("ix_llm_usage_created", table_name="llm_usage_events")
    op.drop_table("llm_usage_events")
