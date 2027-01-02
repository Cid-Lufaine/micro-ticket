"""Who has done the simulated email and ID check (IMP-59), learnt from user.identity_changed."""
from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.execute("CREATE TABLE identity_checks (user_id uuid PRIMARY KEY, verified boolean NOT NULL, "
               "changed_at timestamptz NOT NULL)")


def downgrade() -> None:
    op.drop_table("identity_checks")
