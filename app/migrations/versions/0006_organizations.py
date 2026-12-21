"""Organisations, rôles, invitations, journal d'audit, documents privés (phase 6).

Révision : 0006_organizations
Parente : 0005_questions_llm_calls

Fait ÉVOLUER l'espace organisations existant, sans le recréer ni le réécrire :
jusqu'ici une organisation n'était qu'un libellé (users.org_name) sur des
comptes au plan « organization », avec un quota par compte (users.custom_quota).
Ces colonnes restent en place, inchangées, et gardent leur sens.

Tables NOUVELLES (SQLite et PostgreSQL) :
  - organizations : nom, plan (configuration, voir config.ORG_PLANS), quota
    mensuel PARTAGÉ par l'organisation (NULL = pas de plafond d'organisation) ;
  - organization_members : un compte appartient à une organisation au plus
    (v1), avec un rôle d'organisation (org_admin, legal_editor, member, read_only) ;
  - organization_invitations : jeton stocké HACHÉ, expiration, révocation ;
  - audit_logs : connexion, consultation, import, export, changement de rôle.

Reprise de l'existant (INSERT uniquement, aucune ligne existante modifiée) :
pour chaque libellé users.org_name distinct des comptes au plan organization,
une organisation est créée et ces comptes y sont rattachés avec le rôle
« member ». Aucun org_admin n'est désigné d'office : le super_admin le choisit.
Le quota d'organisation reste NULL : rien ne change pour ces comptes.

PostgreSQL uniquement (pgvector, Row-Level Security) :
  - org_documents, org_files (originaux CHIFFRÉS par l'application),
    document_chunks : organization_id NOT NULL, RLS ACTIVÉE ET FORCÉE (le
    propriétaire des tables, qui est aussi l'utilisateur de l'application, y
    est soumis). Politique : organization_id = current_setting('app.current_org').
    Sans contexte d'organisation posé dans la transaction, aucune ligne n'est
    visible ni insérable.

Downgrade : supprime les tables de cette révision (et donc les organisations,
membres, invitations, journaux et documents privés créés depuis). Les
colonnes historiques users.org_name et users.custom_quota n'ont jamais été
touchées : l'espace organisations d'avant fonctionne à l'identique.
"""
import re
import unicodedata
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0006_organizations"
down_revision = "0005_questions_llm_calls"
branch_labels = None
depends_on = None

ORG_ROLES = ("org_admin", "legal_editor", "member", "read_only")
DOC_STATUSES = ("ready", "failed")
RLS_TABLES = ("org_documents", "org_files", "document_chunks")
# Contexte d'organisation posé par l'application (SET LOCAL via set_config).
# NULLIF : un contexte vide donne NULL, donc aucune ligne.
ORG_PREDICATE = ("organization_id = NULLIF(current_setting('app.current_org', true), '')::bigint")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _slug(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "organisation"


def upgrade() -> None:
    pg = _is_postgres()
    pk = "SERIAL PRIMARY KEY" if pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts = "TEXT"  # même convention que les tables historiques (ISO 8601, UTC)

    op.execute(f"""
CREATE TABLE organizations (
    id              {pk},
    name            TEXT NOT NULL,
    slug            TEXT NOT NULL UNIQUE,
    plan_code       TEXT NOT NULL DEFAULT 'organization',
    monthly_quota   INTEGER CHECK (monthly_quota IS NULL OR monthly_quota > 0),
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    created_by      TEXT,
    created_at      {ts} NOT NULL
)""")
    op.execute(f"""
CREATE TABLE organization_members (
    id              {pk},
    organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id         INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    role            TEXT NOT NULL DEFAULT 'member' CHECK ({_in('role', ORG_ROLES)}),
    invited_by      TEXT,
    created_at      {ts} NOT NULL
)""")
    op.execute("CREATE INDEX ix_org_members_org ON organization_members (organization_id)")
    op.execute(f"""
CREATE TABLE organization_invitations (
    id              {pk},
    organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    email           TEXT NOT NULL,
    role            TEXT NOT NULL CHECK ({_in('role', ORG_ROLES)}),
    token_hash      TEXT NOT NULL UNIQUE,
    expires_at      {ts} NOT NULL,
    created_by      TEXT NOT NULL,
    created_at      {ts} NOT NULL,
    accepted_at     {ts},
    accepted_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    revoked_at      {ts}
)""")
    op.execute("CREATE INDEX ix_org_invitations_org ON organization_invitations (organization_id)")
    op.execute(f"""
CREATE TABLE audit_logs (
    id              {pk},
    organization_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL,
    actor_user_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email     TEXT,
    action          TEXT NOT NULL,
    target_type     TEXT,
    target_id       TEXT,
    details         TEXT,
    ip              TEXT,
    created_at      {ts} NOT NULL
)""")
    op.execute("CREATE INDEX ix_audit_org_created ON audit_logs (organization_id, created_at)")
    op.execute("CREATE INDEX ix_audit_created ON audit_logs (created_at)")

    _backfill()

    if pg:
        _private_documents()


def _backfill() -> None:
    """Une organisation par libellé org_name existant ; INSERT seulement."""
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, org_name FROM users WHERE plan = 'organization' "
        "AND org_name IS NOT NULL AND TRIM(org_name) <> '' ORDER BY id")).fetchall()
    now = datetime.now(timezone.utc).isoformat()
    by_name: dict[str, int] = {}
    used_slugs: set[str] = set()
    for user_id, org_name in rows:
        name = org_name.strip()
        key = name.lower()
        if key not in by_name:
            slug = base = _slug(name)
            n = 2
            while slug in used_slugs:
                slug, n = f"{base}-{n}", n + 1
            used_slugs.add(slug)
            bind.execute(sa.text(
                "INSERT INTO organizations (name, slug, plan_code, created_by, created_at) "
                "VALUES (:name, :slug, 'organization', 'migration-0006', :now)"),
                {"name": name, "slug": slug, "now": now})
            by_name[key] = bind.execute(sa.text(
                "SELECT id FROM organizations WHERE slug = :slug"), {"slug": slug}).scalar()
        bind.execute(sa.text(
            "INSERT INTO organization_members (organization_id, user_id, role, invited_by, "
            "created_at) VALUES (:org, :uid, 'member', 'migration-0006', :now)"),
            {"org": by_name[key], "uid": user_id, "now": now})


def _private_documents() -> None:
    op.execute(f"""
CREATE TABLE org_documents (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    title               TEXT NOT NULL,
    original_filename   TEXT NOT NULL,
    file_format         TEXT NOT NULL,
    checksum            TEXT NOT NULL,
    storage_key         TEXT NOT NULL UNIQUE,
    size                BIGINT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'ready' CHECK ({_in('status', DOC_STATUSES)}),
    page_count          INTEGER,
    chunk_count         INTEGER NOT NULL DEFAULT 0,
    flagged_chunks      INTEGER NOT NULL DEFAULT 0,
    uploaded_by         TEXT NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (organization_id, checksum)
)""")
    op.execute("""
CREATE TABLE org_files (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    storage_key         TEXT NOT NULL UNIQUE,
    key_version         INTEGER NOT NULL,
    size                BIGINT NOT NULL,
    data                BYTEA NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("""
CREATE TABLE document_chunks (
    id                  BIGSERIAL PRIMARY KEY,
    organization_id     BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    document_id         BIGINT NOT NULL REFERENCES org_documents(id) ON DELETE CASCADE,
    chunk_index         INTEGER NOT NULL,
    page_number         INTEGER,
    text                TEXT NOT NULL,
    injection_flags     JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding           vector,
    embedding_model     TEXT,
    tsv                 tsvector GENERATED ALWAYS AS (to_tsvector('french', text)) STORED,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
)""")
    op.execute("CREATE INDEX ix_document_chunks_org ON document_chunks (organization_id, document_id)")
    op.execute("CREATE INDEX ix_document_chunks_tsv ON document_chunks USING GIN (tsv)")
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY org_isolation ON {table} "
                   f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})")


def downgrade() -> None:
    if _is_postgres():
        for table in ("document_chunks", "org_files", "org_documents"):
            op.execute(f"DROP TABLE IF EXISTS {table}")
    for table in ("audit_logs", "organization_invitations", "organization_members",
                  "organizations"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
