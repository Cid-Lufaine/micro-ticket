"""Ticket cancellation (UC14, R12) and the event's cancellation window."""
from alembic import op

revision = "0004"
down_revision = "0003"

UPGRADE = """
ALTER TABLE events ADD COLUMN cancellation_window_hours integer NOT NULL DEFAULT 48
    CONSTRAINT ck_events_cancellation_window CHECK (cancellation_window_hours >= 0);
ALTER TABLE tickets ADD COLUMN cancelled_at timestamptz,
    ADD COLUMN cancellation_reason varchar(20)
        CONSTRAINT ck_tickets_cancellation_reason
        CHECK (cancellation_reason IN ('HOLDER_CANCELLED','EVENT_CANCELLED')),
    ADD COLUMN refund_minor bigint CONSTRAINT ck_tickets_refund CHECK (refund_minor >= 0),
    ADD CONSTRAINT ck_tickets_cancelled CHECK ((status = 'CANCELLED') = (cancelled_at IS NOT NULL)
        AND (cancelled_at IS NULL) = (cancellation_reason IS NULL)
        AND (cancelled_at IS NULL) = (refund_minor IS NULL));
"""

DOWNGRADE = """
ALTER TABLE tickets DROP CONSTRAINT ck_tickets_cancelled, DROP COLUMN refund_minor,
    DROP COLUMN cancellation_reason, DROP COLUMN cancelled_at;
ALTER TABLE events DROP COLUMN cancellation_window_hours;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
