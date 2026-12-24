"""Veille réglementaire (phase 10) : articles suivis et alertes.

Révision : 0010_regulatory_watch
Parente : 0009_organization_workspace

Additive : deux tables NOUVELLES, PostgreSQL uniquement (comme le corpus
djibouti_law auquel elles se rapportent) :
  - legal_article_follows : un compte suit un article du corpus PUBLIC, identifié
    par (document, numéro d'article) pour survivre aux nouvelles versions, ou le
    texte entier (scope 'document', article_number NULL) ;
  - regulatory_alerts : une alerte par article suivi et par événement (nouvelle
    version publiée qui modifie ou retire l'article, acte modificatif publié,
    statut juridique documenté), dédoublonnée par event_key.

Aucune donnée d'organisation ni document privé : pas de RLS (corpus public),
chaque lecture est filtrée par user_id côté serveur. Aucune table existante
n'est modifiée.

Downgrade : supprime les deux tables (suivis et alertes), rien d'autre.
"""
from alembic import op

revision = "0010_regulatory_watch"
down_revision = "0009_organization_workspace"
branch_labels = None
depends_on = None

KINDS = ("modified", "removed", "amended", "repealed", "status_changed", "new_version")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    op.execute("""
CREATE TABLE legal_article_follows (
    id              BIGSERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    document_id     BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE CASCADE,
    scope           TEXT NOT NULL DEFAULT 'article' CHECK (scope IN ('article', 'document')),
    article_number  TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((scope = 'article') = (article_number IS NOT NULL))
)""")
    op.execute("CREATE UNIQUE INDEX ux_follows_article ON legal_article_follows "
               "(user_id, document_id, article_number) WHERE scope = 'article'")
    op.execute("CREATE UNIQUE INDEX ux_follows_document ON legal_article_follows "
               "(user_id, document_id) WHERE scope = 'document'")
    op.execute("CREATE INDEX ix_follows_article ON legal_article_follows "
               "(document_id, article_number)")
    kinds = ", ".join(f"'{k}'" for k in KINDS)
    op.execute(f"""
CREATE TABLE regulatory_alerts (
    id                  BIGSERIAL PRIMARY KEY,
    follow_id           BIGINT NOT NULL REFERENCES legal_article_follows(id) ON DELETE CASCADE,
    user_id             INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind                TEXT NOT NULL CHECK (kind IN ({kinds})),
    document_id         BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE CASCADE,
    article_number      TEXT,
    version_id          BIGINT REFERENCES legal_document_versions(id) ON DELETE SET NULL,
    previous_version_id BIGINT REFERENCES legal_document_versions(id) ON DELETE SET NULL,
    amendment_id        BIGINT REFERENCES legal_amendments(id) ON DELETE SET NULL,
    event_key           TEXT NOT NULL,
    details             JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    read_at             TIMESTAMPTZ,
    UNIQUE (follow_id, event_key)
)""")
    op.execute("CREATE INDEX ix_alerts_user ON regulatory_alerts (user_id, read_at, id DESC)")


def downgrade() -> None:
    if _is_postgres():
        op.execute("DROP TABLE IF EXISTS regulatory_alerts")
        op.execute("DROP TABLE IF EXISTS legal_article_follows")
