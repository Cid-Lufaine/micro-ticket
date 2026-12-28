"""When each zone's availability was last announced, to refresh the quiet ones (SAD S4)."""
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("ALTER TABLE zones ADD COLUMN announced_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE zones DROP COLUMN announced_at")
