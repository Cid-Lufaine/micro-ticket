"""Partial/full refunds per ticket_id and processed_messages for ticket.cancelled (K2)."""
from alembic import op

revision = "0003"
down_revision = "0002"

TABLES = """
CREATE TABLE processed_messages (
    consumer varchar(100) NOT NULL,
    event_id uuid NOT NULL,
    type varchar(100) NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer, event_id)
);

CREATE TABLE refunds (
    id uuid PRIMARY KEY,
    payment_id uuid NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
    ticket_id uuid NOT NULL CONSTRAINT uq_refunds_ticket UNIQUE,
    amount_minor bigint NOT NULL CONSTRAINT ck_refunds_amount CHECK (amount_minor >= 0),
    reason varchar(30) NOT NULL CONSTRAINT ck_refunds_reason
        CHECK (reason IN ('HOLDER_CANCELLED', 'EVENT_CANCELLED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_refunds_payment ON refunds (payment_id);
"""


def upgrade() -> None:
    op.execute(TABLES)


def downgrade() -> None:
    op.drop_table("refunds")
    op.drop_table("processed_messages")
