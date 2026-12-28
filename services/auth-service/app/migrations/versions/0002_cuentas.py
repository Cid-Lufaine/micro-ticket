"""Cuentas, refresh tokens, enlaces de recuperación y claves de firma (Fase 6)."""
from alembic import op

revision = "0002"
down_revision = "0001"

TABLES = """
CREATE TABLE accounts (
    id uuid PRIMARY KEY,
    email varchar(254) NOT NULL CONSTRAINT uq_accounts_email UNIQUE
        CONSTRAINT ck_accounts_email CHECK (email = lower(btrim(email))),
    password_hash varchar(255) NOT NULL,
    role varchar(10) NOT NULL DEFAULT 'user' CONSTRAINT ck_accounts_role CHECK (role IN ('user','manager')),
    verified_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    password_changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE refresh_tokens (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    family_id uuid NOT NULL,
    token_hash char(64) NOT NULL CONSTRAINT uq_refresh_tokens_hash UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    revoked_at timestamptz
);
CREATE INDEX ix_refresh_tokens_family ON refresh_tokens (family_id);
CREATE INDEX ix_refresh_tokens_account ON refresh_tokens (account_id) WHERE revoked_at IS NULL;
CREATE INDEX ix_refresh_tokens_expires ON refresh_tokens (expires_at);
CREATE TABLE password_resets (
    token_hash char(64) PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    used_at timestamptz
);
CREATE INDEX ix_password_resets_expires ON password_resets (expires_at);
CREATE TABLE signing_keys (
    kid varchar(64) PRIMARY KEY,
    private_pem text NOT NULL,
    public_jwk jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
"""


def upgrade() -> None:
    op.execute(TABLES)


def downgrade() -> None:
    for table in ("signing_keys", "password_resets", "refresh_tokens", "accounts"):
        op.drop_table(table)
