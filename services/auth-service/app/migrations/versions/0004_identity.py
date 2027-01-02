"""Date of the simulated email and ID check of the profile (IMP-59). No service enforces it."""
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("ALTER TABLE accounts ADD COLUMN identity_verified_at timestamptz")


def downgrade() -> None:
    op.drop_column("accounts", "identity_verified_at")
