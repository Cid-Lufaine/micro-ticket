"""Allow a buyer to purchase again if every ticket from their confirmed reservation was cancelled."""
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.execute("ALTER TABLE reservations ADD COLUMN active_buyer boolean NOT NULL DEFAULT true")
    op.execute(
        "UPDATE reservations r SET active_buyer = false "
        "FROM orders o WHERE o.reservation_id = r.id AND r.status = 'CONFIRMED' "
        "AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.order_id = o.id AND t.status = 'ISSUED')"
    )
    op.execute("DROP INDEX uq_reservations_live")
    op.execute(
        "CREATE UNIQUE INDEX uq_reservations_live ON reservations (event_id, buyer_id) "
        "WHERE status IN ('ACTIVE','PAYING','CONFIRMED') AND active_buyer"
    )


def downgrade() -> None:
    op.execute("DROP INDEX uq_reservations_live")
    op.execute(
        "CREATE UNIQUE INDEX uq_reservations_live ON reservations (event_id, buyer_id) "
        "WHERE status IN ('ACTIVE','PAYING','CONFIRMED')"
    )
    op.execute("ALTER TABLE reservations DROP COLUMN active_buyer")
