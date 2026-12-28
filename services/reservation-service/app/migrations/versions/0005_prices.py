"""Price changes while PAUSED (UC18, R14) and the price each seat was sold at (refunds, R12)."""
from alembic import op

revision = "0005"
down_revision = "0004"

# reservation_seats.price_minor is nullable so that the previous version can still insert during an update or
# after a rollback; readers fall back to the seat's price.
UPGRADE = """
ALTER TABLE zones ADD COLUMN priced_at timestamptz;
ALTER TABLE reservation_seats ADD COLUMN price_minor bigint
    CONSTRAINT ck_reservation_seats_price CHECK (price_minor >= 0);
UPDATE reservation_seats rs SET price_minor = s.price_minor FROM seats s
    WHERE (s.event_id, s.seat_id) = (rs.event_id, rs.seat_id);
"""

DOWNGRADE = """
ALTER TABLE reservation_seats DROP COLUMN price_minor;
ALTER TABLE zones DROP COLUMN priced_at;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
