"""Analyses de contrats (phase 7).

Révision : 0007_contract_analyses
Parente : 0006_organizations

Additive : une table NOUVELLE, contract_analyses, PostgreSQL uniquement (comme
les documents privés auxquels elle se rattache). organization_id NOT NULL,
Row-Level Security ACTIVÉE ET FORCÉE avec la même politique que 0006
(app.current_org) : sans contexte d'organisation, aucune ligne.

Downgrade : supprime la table (et les analyses enregistrées depuis). Aucune
autre table n'est touchée.
"""
from alembic import op

revision = "0007_contract_analyses"
down_revision = "0006_organizations"
branch_labels = None
depends_on = None

ORG_PREDICATE = ("organization_id = NULLIF(current_setting('app.current_org', true), '')::bigint")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute("""
CREATE TABLE contract_analyses (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id         BIGINT NOT NULL REFERENCES org_documents(id) ON DELETE CASCADE,
    status              TEXT NOT NULL CHECK (status IN ('done', 'partial', 'failed')),
    result              JSONB NOT NULL,
    provider            TEXT,
    model               TEXT,
    llm_calls           INTEGER NOT NULL DEFAULT 0,
    created_by          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_contract_analyses_doc ON contract_analyses "
               "(organization_id, document_id, id)")
    op.execute("ALTER TABLE contract_analyses ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE contract_analyses FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY org_isolation ON contract_analyses "
               f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})")


def downgrade() -> None:
    if _is_postgres():
        op.execute("DROP TABLE IF EXISTS contract_analyses")
