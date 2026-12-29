"""Checkout, orders and tickets (Phase 3)."""
from alembic import op

revision = "0003"
down_revision = "0002"

UPGRADE = """
ALTER TABLE reservations ADD COLUMN close_reason varchar(30);
UPDATE reservations SET close_reason = 'EXPIRED' WHERE status = 'EXPIRED';
CREATE INDEX ix_reservations_paying ON reservations (expires_at) WHERE status = 'PAYING';
CREATE TABLE orders (
    id uuid PRIMARY KEY,
    reservation_id uuid NOT NULL CONSTRAINT uq_orders_reservation UNIQUE REFERENCES reservations,
    event_id uuid NOT NULL REFERENCES events,
    buyer_id uuid NOT NULL,
    status varchar(20) NOT NULL CONSTRAINT ck_orders_status CHECK (status IN
        ('PENDING_PAYMENT','PAYMENT_UNCERTAIN','PAID','PAYMENT_FAILED','EXPIRED_UNPAID')),
    total_minor bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    uncertain_at timestamptz,
    resolved_at timestamptz,
    next_check_at timestamptz NOT NULL,
    -- Compensation (S2 step 7): noted together with the finding; a task carries it out.
    payment_id uuid,
    refund_status varchar(10)
        CONSTRAINT ck_orders_refund CHECK (refund_status IN ('REQUESTED','DONE')),
    refund_next_at timestamptz,
    CONSTRAINT ck_orders_resolved CHECK
        ((status IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN')) = (resolved_at IS NULL)),
    CONSTRAINT ck_orders_refund_state CHECK (refund_status IS NULL
        OR (payment_id IS NOT NULL AND status IN ('PAYMENT_FAILED','EXPIRED_UNPAID')))
);
CREATE INDEX ix_orders_pending ON orders (next_check_at)
    WHERE status IN ('PENDING_PAYMENT','PAYMENT_UNCERTAIN');
CREATE INDEX ix_orders_refund ON orders (refund_next_at) WHERE refund_status = 'REQUESTED';
CREATE TABLE tickets (
    id uuid PRIMARY KEY,
    event_id uuid NOT NULL,
    seat_id varchar(64) NOT NULL,
    order_id uuid NOT NULL REFERENCES orders,
    holder_id uuid NOT NULL,
    payer_id uuid NOT NULL,
    status varchar(10) NOT NULL DEFAULT 'ISSUED'
        CONSTRAINT ck_tickets_status CHECK (status IN ('ISSUED','CANCELLED')),
    issued_at timestamptz NOT NULL,
    FOREIGN KEY (event_id, seat_id) REFERENCES seats
);
-- I1
CREATE UNIQUE INDEX uq_tickets_seat ON tickets (event_id, seat_id) WHERE status = 'ISSUED';
CREATE INDEX ix_tickets_order ON tickets (order_id);
CREATE INDEX ix_tickets_holder ON tickets (holder_id, issued_at, id);
CREATE INDEX ix_tickets_payer ON tickets (payer_id, issued_at, id);
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute("DROP TABLE tickets; DROP TABLE orders; DROP INDEX ix_reservations_paying; "
               "ALTER TABLE reservations DROP COLUMN close_reason")
