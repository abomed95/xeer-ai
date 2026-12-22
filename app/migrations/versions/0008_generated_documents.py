"""Génération documentaire (phase 8).

Révision : 0008_generated_documents
Parente : 0007_contract_analyses

Additive : une table NOUVELLE, generated_documents, PostgreSQL uniquement.
organization_id NOT NULL, Row-Level Security ACTIVÉE ET FORCÉE, même politique
que 0006/0007 (app.current_org) : sans contexte d'organisation, aucune ligne.

Downgrade : supprime la table (et les projets enregistrés depuis). Aucune
autre table n'est touchée.
"""
from alembic import op

revision = "0008_generated_documents"
down_revision = "0007_contract_analyses"
branch_labels = None
depends_on = None

ORG_PREDICATE = ("organization_id = NULLIF(current_setting('app.current_org', true), '')::bigint")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute("""
CREATE TABLE generated_documents (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    doc_type            TEXT NOT NULL CHECK (doc_type IN ('note', 'consultation', 'courrier')),
    title               TEXT NOT NULL,
    content             JSONB NOT NULL,
    provider            TEXT,
    model               TEXT,
    llm_calls           INTEGER NOT NULL DEFAULT 0,
    created_by          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_generated_documents_org ON generated_documents "
               "(organization_id, id)")
    op.execute("ALTER TABLE generated_documents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE generated_documents FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY org_isolation ON generated_documents "
               f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})")


def downgrade() -> None:
    if _is_postgres():
        op.execute("DROP TABLE IF EXISTS generated_documents")
