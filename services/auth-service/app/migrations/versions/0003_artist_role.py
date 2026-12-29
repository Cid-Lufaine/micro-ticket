"""Allow artist role alongside user and manager in accounts."""
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE accounts DROP CONSTRAINT ck_accounts_role; "
        "ALTER TABLE accounts ADD CONSTRAINT ck_accounts_role CHECK (role IN ('user','artist','manager'));"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE accounts DROP CONSTRAINT ck_accounts_role; "
        "ALTER TABLE accounts ADD CONSTRAINT ck_accounts_role CHECK (role IN ('user','manager'));"
    )
