"""Version 1.1.0 (SAD 4.7): name of the city in each event. Nullable, so version 1.0.0 can still insert events."""
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE events ADD COLUMN city_name varchar(80);
        UPDATE events e SET city_name = c.name FROM venues v JOIN cities c ON c.id = v.city_id WHERE v.id = e.venue_id;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE events DROP COLUMN city_name")
