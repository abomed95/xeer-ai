"""Corpus du moteur Droit de Djibouti (djibouti_law) : tables PostgreSQL + pgvector.

Révision : 0003_law_corpus
Parente : 0002_conversations_engine

Additive : quatre tables NOUVELLES, aucune table existante n'est touchée.
L'ancienne version de l'application les ignore, un retour arrière par bascule
de trafic reste donc possible sans toucher à la base.

PostgreSQL uniquement (pgvector, tsvector). Sur SQLite (développement, tests),
la révision ne crée rien : le moteur Droit y est indisponible.

Extension « vector » : elle n'est pas « trusted », le rôle d'exécution
(xeer_rt, ordinaire) ne peut pas la créer. Elle doit être installée AVANT par
deploy/gcp/enable-pgvector.sh (utilisateur membre de cloudsqlsuperuser). La
migration tente un CREATE EXTENSION IF NOT EXISTS (suffisant en local ou si le
rôle a les droits) puis, si l'extension manque, échoue avec un message
explicite : la révision Cloud Run candidate ne démarre pas, le trafic reste
sur l'ancienne. Le downgrade ne supprime pas l'extension (elle n'appartient
pas au rôle d'exécution et ne contient aucune donnée).

Colonne embedding : type `vector` SANS dimension fixe, pour pouvoir changer de
modèle d'embeddings sans migration (la colonne embedding_model dit lequel a
produit chaque vecteur, et la recherche filtre dessus). Contrepartie : pas
d'index HNSW/IVFFlat possible, donc un parcours exact. Suffisant pour le pilote
(quelques centaines d'articles) ; un index viendra avec une dimension figée.
"""
import sqlalchemy as sa
from alembic import op

revision = "0003_law_corpus"
down_revision = "0002_conversations_engine"
branch_labels = None
depends_on = None

VALIDATION_STATUSES = ("draft", "pending_review", "validated", "published",
                       "rejected", "archived")
LEGAL_STATUSES = ("in_force", "amended", "repealed", "to_verify")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _ensure_vector_extension() -> None:
    bind = op.get_bind()
    installed = bind.execute(sa.text(
        "SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar()
    if installed:
        return
    available = bind.execute(sa.text(
        "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar()
    if available:
        # SAVEPOINT : un refus de droits ne doit pas annuler la transaction.
        try:
            with bind.begin_nested():
                bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
            return
        except sa.exc.DBAPIError:
            pass
    raise RuntimeError(
        "Extension PostgreSQL « vector » (pgvector) absente et non installable par "
        "ce rôle. Lancer deploy/gcp/enable-pgvector.sh (staging, puis production) "
        "avant de déployer cette version. Aucune table n'a été créée."
    )


def upgrade() -> None:
    if not _is_postgres():
        return
    _ensure_vector_extension()

    op.execute(f"""
CREATE TABLE legal_documents (
    id                  BIGSERIAL PRIMARY KEY,
    document_id         TEXT NOT NULL UNIQUE,
    title               TEXT NOT NULL,
    domain              TEXT,
    category            TEXT,
    document_type       TEXT NOT NULL,
    official_reference  TEXT,
    issuing_authority   TEXT,
    publication_date    DATE,
    effective_from      DATE,
    effective_to        DATE,
    legal_status        TEXT NOT NULL DEFAULT 'to_verify'
                        CHECK ({_in('legal_status', LEGAL_STATUSES)}),
    language            TEXT NOT NULL DEFAULT 'fr',
    source_url          TEXT,
    -- NULL = corpus public ; renseigné plus tard pour les documents privés
    -- d'une organisation (phase 6, avec Row-Level Security).
    organization_id     BIGINT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")

    op.execute(f"""
CREATE TABLE legal_document_versions (
    id                  BIGSERIAL PRIMARY KEY,
    document_id         BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE RESTRICT,
    version_label       TEXT,
    source_file         TEXT NOT NULL,
    original_filename   TEXT,
    checksum            TEXT NOT NULL UNIQUE,
    file_size           BIGINT NOT NULL,
    page_count          INTEGER,
    language            TEXT,
    publication_date    DATE,
    effective_from      DATE,
    effective_to        DATE,
    amendment_references JSONB NOT NULL DEFAULT '[]'::jsonb,
    validation_status   TEXT NOT NULL DEFAULT 'draft'
                        CHECK ({_in('validation_status', VALIDATION_STATUSES)}),
    validated_by        TEXT,
    validation_date     TIMESTAMPTZ,
    ingestion_report    JSONB,
    embedding_model     TEXT,
    created_by          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")

    op.execute(f"""
CREATE TABLE legal_articles (
    id                  BIGSERIAL PRIMARY KEY,
    version_id          BIGINT NOT NULL REFERENCES legal_document_versions(id) ON DELETE CASCADE,
    document_id         BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE RESTRICT,
    position            INTEGER NOT NULL,
    article_number      TEXT,
    article_label       TEXT,
    chunk_index         INTEGER NOT NULL DEFAULT 0,
    chunk_count         INTEGER NOT NULL DEFAULT 1,
    book                TEXT,
    title_heading       TEXT,
    chapter             TEXT,
    section             TEXT,
    breadcrumb          TEXT NOT NULL,
    text                TEXT NOT NULL,
    indexed_text        TEXT NOT NULL,
    page_number         INTEGER,
    page_end            INTEGER,
    amendment_references JSONB NOT NULL DEFAULT '[]'::jsonb,
    legal_status        TEXT NOT NULL DEFAULT 'to_verify'
                        CHECK ({_in('legal_status', LEGAL_STATUSES)}),
    validation_status   TEXT NOT NULL DEFAULT 'draft'
                        CHECK ({_in('validation_status', VALIDATION_STATUSES)}),
    validated_by        TEXT,
    validation_date     TIMESTAMPTZ,
    effective_from      DATE,
    effective_to        DATE,
    checksum            TEXT NOT NULL,
    embedding           vector,
    embedding_model     TEXT,
    organization_id     BIGINT,
    tsv                 tsvector GENERATED ALWAYS AS (to_tsvector('french', indexed_text)) STORED,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_legal_articles_tsv ON legal_articles USING GIN (tsv)")
    op.execute("CREATE INDEX ix_legal_articles_number ON legal_articles (document_id, article_number)")
    op.execute("CREATE INDEX ix_legal_articles_searchable ON legal_articles "
               "(validation_status, legal_status) WHERE organization_id IS NULL")
    op.execute("CREATE INDEX ix_legal_articles_version ON legal_articles (version_id)")

    op.execute("""
CREATE TABLE document_validations (
    id                  BIGSERIAL PRIMARY KEY,
    document_id         BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE RESTRICT,
    version_id          BIGINT REFERENCES legal_document_versions(id) ON DELETE CASCADE,
    article_id          BIGINT REFERENCES legal_articles(id) ON DELETE SET NULL,
    action              TEXT NOT NULL
                        CHECK (action IN ('ingest', 'correct', 'validate', 'reject',
                                          'publish', 'archive', 'set_status')),
    actor               TEXT NOT NULL,
    from_status         TEXT,
    to_status           TEXT,
    details             JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_document_validations_version ON document_validations (version_id)")


def downgrade() -> None:
    if not _is_postgres():
        return
    # Ordre inverse des clés étrangères. L'extension « vector » est conservée.
    for table in ("document_validations", "legal_articles",
                  "legal_document_versions", "legal_documents"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
