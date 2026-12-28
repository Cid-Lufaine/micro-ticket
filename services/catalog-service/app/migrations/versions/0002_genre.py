"""Music genre of each event: shown and filtered in the public catalogue."""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE events ADD COLUMN genre varchar(20) NOT NULL DEFAULT 'other'
            CONSTRAINT ck_events_genre CHECK (genre IN ('rock', 'pop', 'electronic', 'indie', 'jazz', 'acoustic',
                                                         'classical', 'latin', 'other'));
        CREATE INDEX ix_events_genre ON events (genre);
    """)


def downgrade() -> None:
    op.execute("DROP INDEX ix_events_genre; ALTER TABLE events DROP COLUMN genre")
