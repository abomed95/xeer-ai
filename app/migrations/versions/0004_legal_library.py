"""Bibliothèque juridique (phase 4) : dépôts, file d'import, amendements, signalements.

Révision : 0004_legal_library
Parente : 0003_law_corpus

Additive et rétrocompatible :
  - trois tables NOUVELLES : legal_files (originaux, bytea), legal_ingestion_jobs
    (file d'import en tâche de fond), legal_amendments (liens d'amendement et
    d'abrogation vers le texte modificatif) ;
  - colonnes NOUVELLES et facultatives : legal_articles.injection_flags /
    injection_reviewed_by / injection_reviewed_at, legal_document_versions.file_format ;
  - le CHECK des actions de document_validations est élargi (amend,
    review_flag, edit_meta). La version 0003 de l'application n'écrit que des
    actions déjà autorisées : elle continue de fonctionner sur ce schéma.

PostgreSQL uniquement, comme 0003. Le downgrade supprime les tables et colonnes
de cette révision ; il remet l'ancien CHECK en NOT VALID, pour ne supprimer
aucune ligne d'historique déjà écrite avec une action nouvelle.
"""
from alembic import op

revision = "0004_legal_library"
down_revision = "0003_law_corpus"
branch_labels = None
depends_on = None

OLD_ACTIONS = ("ingest", "correct", "validate", "reject", "publish", "archive", "set_status")
NEW_ACTIONS = OLD_ACTIONS + ("amend", "review_flag", "edit_meta")
JOB_STATUSES = ("queued", "running", "done", "failed", "duplicate")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return

    op.execute("""
CREATE TABLE legal_files (
    id              BIGSERIAL PRIMARY KEY,
    storage_key     TEXT NOT NULL UNIQUE,
    checksum        TEXT NOT NULL,
    content_type    TEXT NOT NULL,
    size            BIGINT NOT NULL,
    data            BYTEA NOT NULL,
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
)""")

    op.execute(f"""
CREATE TABLE legal_ingestion_jobs (
    id                  BIGSERIAL PRIMARY KEY,
    status              TEXT NOT NULL DEFAULT 'queued' CHECK ({_in('status', JOB_STATUSES)}),
    document_id         TEXT NOT NULL,
    original_filename   TEXT NOT NULL,
    file_format         TEXT,
    checksum            TEXT NOT NULL,
    file_size           BIGINT NOT NULL,
    storage_key         TEXT,
    meta                JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    version_label       TEXT,
    allow_ocr           BOOLEAN NOT NULL DEFAULT TRUE,
    attempts            INTEGER NOT NULL DEFAULT 0,
    error               TEXT,
    error_stage         TEXT,
    version_id          BIGINT REFERENCES legal_document_versions(id) ON DELETE SET NULL,
    duplicate_of        BIGINT REFERENCES legal_document_versions(id) ON DELETE SET NULL,
    report              JSONB,
    created_by          TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at          TIMESTAMPTZ,
    heartbeat_at        TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ
)""")
    op.execute("CREATE INDEX ix_legal_ingestion_jobs_status ON legal_ingestion_jobs (status, id)")

    op.execute("""
CREATE TABLE legal_amendments (
    id                      BIGSERIAL PRIMARY KEY,
    target_article_id       BIGINT NOT NULL REFERENCES legal_articles(id) ON DELETE CASCADE,
    target_version_id       BIGINT NOT NULL REFERENCES legal_document_versions(id) ON DELETE CASCADE,
    amending_document_id    BIGINT NOT NULL REFERENCES legal_documents(id) ON DELETE RESTRICT,
    amending_article_number TEXT,
    effect                  TEXT NOT NULL CHECK (effect IN ('amended', 'repealed')),
    effective_date          DATE,
    note                    TEXT NOT NULL,
    previous_legal_status   TEXT,
    created_by              TEXT NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_legal_amendments_target ON legal_amendments (target_article_id)")
    op.execute("CREATE INDEX ix_legal_amendments_source ON legal_amendments (amending_document_id)")

    op.execute("ALTER TABLE legal_articles "
               "ADD COLUMN injection_flags JSONB NOT NULL DEFAULT '[]'::jsonb, "
               "ADD COLUMN injection_reviewed_by TEXT, "
               "ADD COLUMN injection_reviewed_at TIMESTAMPTZ")
    op.execute("ALTER TABLE legal_document_versions ADD COLUMN file_format TEXT")

    op.execute("ALTER TABLE document_validations DROP CONSTRAINT IF EXISTS "
               "document_validations_action_check")
    op.execute("ALTER TABLE document_validations ADD CONSTRAINT document_validations_action_check "
               f"CHECK ({_in('action', NEW_ACTIONS)})")


def downgrade() -> None:
    if not _is_postgres():
        return
    op.execute("ALTER TABLE document_validations DROP CONSTRAINT IF EXISTS "
               "document_validations_action_check")
    # NOT VALID : les lignes existantes (actions nouvelles) restent, seules les
    # nouvelles écritures sont contrôlées. Aucun historique n'est supprimé.
    op.execute("ALTER TABLE document_validations ADD CONSTRAINT document_validations_action_check "
               f"CHECK ({_in('action', OLD_ACTIONS)}) NOT VALID")
    op.execute("ALTER TABLE legal_document_versions DROP COLUMN IF EXISTS file_format")
    op.execute("ALTER TABLE legal_articles DROP COLUMN IF EXISTS injection_reviewed_at, "
               "DROP COLUMN IF EXISTS injection_reviewed_by, DROP COLUMN IF EXISTS injection_flags")
    for table in ("legal_amendments", "legal_ingestion_jobs", "legal_files"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
