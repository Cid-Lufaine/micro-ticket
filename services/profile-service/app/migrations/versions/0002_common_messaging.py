"""Outbox and processed_messages in the shape of ticketguard-common (relay with SKIP LOCKED,
idempotency per consumer). The tables of 0001 never held data that must survive: they are replaced."""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
DROP TABLE outbox;
DROP TABLE processed_messages;
CREATE TABLE outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE,
    type varchar(100) NOT NULL,
    envelope jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX ix_outbox_pending ON outbox (id) WHERE published_at IS NULL;
CREATE TABLE processed_messages (
    consumer varchar(100) NOT NULL,
    event_id uuid NOT NULL,
    type varchar(100) NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer, event_id)
);
""")


def downgrade() -> None:
    op.execute("""
DROP TABLE outbox;
DROP TABLE processed_messages;
CREATE TABLE outbox (
    event_id uuid PRIMARY KEY, type text NOT NULL, routing_key text NOT NULL, payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), published_at timestamptz);
CREATE INDEX ix_outbox_unpublished ON outbox (created_at) WHERE published_at IS NULL;
CREATE TABLE processed_messages (event_id uuid PRIMARY KEY, processed_at timestamptz NOT NULL DEFAULT now());
""")
