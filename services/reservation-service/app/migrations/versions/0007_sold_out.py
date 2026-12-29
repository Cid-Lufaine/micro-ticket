"""Whether every seat of the event is sold, to announce it once (event.sold_out)."""
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("ALTER TABLE events ADD COLUMN sold_out boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE events DROP COLUMN sold_out")
