"""Élargissement du corpus (phase 12) : plan de corpus et évaluations par domaine.

Révision : 0011_corpus_campaigns
Parente : 0010_regulatory_watch

Additive : deux tables NOUVELLES, PostgreSQL uniquement (comme le corpus djibouti_law) :
  - legal_corpus_targets : plan de corpus d'une campagne, saisi par les éditeurs
    juridiques (texte à réunir, référence officielle si connue, statut, lien
    facultatif vers le document déposé). Rien n'y est pré-rempli ;
  - legal_domain_eval_runs : évaluations enregistrées d'une campagne (métriques,
    empreinte du jeu d'évaluation, empreinte du corpus au moment de la mesure).

Corpus public : pas de RLS. Aucune table existante n'est modifiée ; la suppression
d'un document met seulement à NULL le lien d'une cible (ON DELETE SET NULL).

Downgrade : supprime les deux tables, rien d'autre.
"""
from alembic import op

revision = "0011_corpus_campaigns"
down_revision = "0010_regulatory_watch"
branch_labels = None
depends_on = None

CAMPAIGNS = ("commercial", "fiscal", "douanier", "bancaire", "penal", "procedure_civile",
             "marches_publics")
STATUSES = ("wanted", "obtained", "not_available")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    campaigns = ", ".join(f"'{c}'" for c in CAMPAIGNS)
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    op.execute(f"""
CREATE TABLE legal_corpus_targets (
    id                  BIGSERIAL PRIMARY KEY,
    campaign            TEXT NOT NULL CHECK (campaign IN ({campaigns})),
    title               TEXT NOT NULL CHECK (length(btrim(title)) > 0),
    official_reference  TEXT,
    issuing_authority   TEXT,
    notes               TEXT,
    status              TEXT NOT NULL DEFAULT 'wanted' CHECK (status IN ({statuses})),
    document_id         BIGINT REFERENCES legal_documents(id) ON DELETE SET NULL,
    created_by          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by          TEXT,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_corpus_targets_campaign ON legal_corpus_targets (campaign)")
    op.execute(f"""
CREATE TABLE legal_domain_eval_runs (
    id              BIGSERIAL PRIMARY KEY,
    campaign        TEXT NOT NULL CHECK (campaign IN ({campaigns})),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by      TEXT NOT NULL,
    k               INTEGER NOT NULL CHECK (k > 0),
    only_validated  BOOLEAN NOT NULL,
    generated       BOOLEAN NOT NULL DEFAULT false,
    eval_sha256     TEXT NOT NULL,
    questions       INTEGER NOT NULL,
    metrics         JSONB NOT NULL,
    corpus          JSONB NOT NULL,
    details         JSONB NOT NULL DEFAULT '[]'::jsonb
)""")
    op.execute("CREATE INDEX ix_domain_eval_runs ON legal_domain_eval_runs "
               "(campaign, created_at DESC)")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("DROP TABLE IF EXISTS legal_domain_eval_runs")
    op.execute("DROP TABLE IF EXISTS legal_corpus_targets")
