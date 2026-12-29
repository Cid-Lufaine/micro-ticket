"""Payments (Phase 3)."""
from alembic import op

revision = "0002"
down_revision = "0001"

TABLES = """
CREATE TABLE payments (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL CONSTRAINT uq_payments_order UNIQUE,
    request_hash char(64) NOT NULL,
    status varchar(10) NOT NULL DEFAULT 'PENDING' CONSTRAINT ck_payments_status
        CHECK (status IN ('PENDING','SUCCEEDED','FAILED','REFUNDED')),
    amount_minor bigint NOT NULL CONSTRAINT ck_payments_amount CHECK (amount_minor >= 0),
    failure_code varchar(20) CONSTRAINT ck_payments_failure
        CHECK (failure_code IN ('declined','psp_timeout')),
    correlation_id varchar(128) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    refunded_at timestamptz,
    next_check_at timestamptz NOT NULL,
    CONSTRAINT ck_payments_failed CHECK ((status = 'FAILED') = (failure_code IS NOT NULL))
);
CREATE INDEX ix_payments_pending ON payments (next_check_at) WHERE status = 'PENDING';
"""


def upgrade() -> None:
    op.execute(TABLES)


def downgrade() -> None:
    op.drop_table("payments")
