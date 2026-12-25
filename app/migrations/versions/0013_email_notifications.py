"""Notifications par email (phase 18) : file d'envoi et préférences.

Révision : 0013_email_notifications
Parente : 0012_llm_usage

Additive : deux tables NOUVELLES, sur SQLite comme sur PostgreSQL :
  - email_outbox : file d'envoi (un email = une ligne ; statut, tentatives,
    dernière erreur). Le corps d'un email qui contient un secret (lien
    d'invitation) n'y est JAMAIS conservé (body_stored = 0) ;
  - user_notification_settings : consentement par compte (alertes de veille par
    email, désactivées par défaut).

Aucune table existante n'est modifiée. Downgrade : supprime les deux tables.
"""
import sqlalchemy as sa
from alembic import op

revision = "0013_email_notifications"
down_revision = "0012_llm_usage"
branch_labels = None
depends_on = None

STATUSES = ("pending", "sending", "sent", "failed")


def upgrade() -> None:
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.create_table(
        "email_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("template", sa.Text(), nullable=False),
        sa.Column("to_email", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("body_stored", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_attempt_at", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.Text(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("related_type", sa.Text(), nullable=True),
        sa.Column("related_id", sa.Text(), nullable=True),
        # Récapitulatif de veille : une ligne par alerte (le corps est reconstruit).
        sa.Column("digest_lines", sa.Text(), nullable=True),
        sa.CheckConstraint(f"status IN ({statuses})", name="ck_email_outbox_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_email_outbox_attempts"),
    )
    op.create_index("ix_email_outbox_status", "email_outbox", ["status", "created_at"])
    op.create_table(
        "user_notification_settings",
        sa.Column("user_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("watch_email", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_notification_settings")
    op.drop_index("ix_email_outbox_status", table_name="email_outbox")
    op.drop_table("email_outbox")
