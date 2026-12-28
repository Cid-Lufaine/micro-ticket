"""Catalog schema, outbox and processed_messages."""
from alembic import op

revision = "0001"
down_revision = None

TABLES = """
CREATE TABLE cities (
    id varchar(32) PRIMARY KEY,
    name varchar(100) NOT NULL,
    country varchar(2) NOT NULL DEFAULT 'MX'
);
CREATE TABLE venues (
    id uuid PRIMARY KEY,
    city_id varchar(32) NOT NULL REFERENCES cities (id),
    name varchar(150) NOT NULL,
    venue_class varchar(1) NOT NULL CONSTRAINT ck_venues_class CHECK (venue_class IN ('A','B','C')),
    shape varchar(20) NOT NULL,
    capacity integer NOT NULL CONSTRAINT ck_venues_capacity CHECK (capacity > 0),
    plan jsonb NOT NULL
);
CREATE INDEX ix_venues_city ON venues (city_id);
CREATE TABLE zones (
    venue_id uuid NOT NULL REFERENCES venues (id),
    zone_id varchar(64) NOT NULL,
    name varchar(100) NOT NULL,
    position integer NOT NULL,
    seat_count integer NOT NULL CONSTRAINT ck_zones_seats CHECK (seat_count > 0),
    default_price_minor bigint NOT NULL,
    layout jsonb NOT NULL,
    PRIMARY KEY (venue_id, zone_id)
);
CREATE TABLE events (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL,
    venue_id uuid NOT NULL REFERENCES venues (id),
    title varchar(200) NOT NULL,
    event_date date NOT NULL,
    starts_at timestamptz NOT NULL,
    sale_opens_at timestamptz NOT NULL,
    queue_opens_at timestamptz,
    status varchar(20) NOT NULL DEFAULT 'DRAFT' CONSTRAINT ck_events_status
        CHECK (status IN ('DRAFT','ON_SALE','PAUSED','CANCELLED','CLOSED')),
    cancellation_window_hours integer NOT NULL DEFAULT 48,
    blocked_seats jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_venue_event_date UNIQUE (venue_id, event_date),
    CONSTRAINT ck_events_queue CHECK (queue_opens_at IS NULL OR queue_opens_at <= sale_opens_at)
);
CREATE INDEX ix_events_owner ON events (owner_id);
CREATE INDEX ix_events_listing ON events (starts_at, id) WHERE status <> 'DRAFT';
CREATE TABLE event_zone_prices (
    event_id uuid NOT NULL REFERENCES events (id),
    zone_id varchar(64) NOT NULL,
    venue_id uuid NOT NULL,
    amount_minor bigint NOT NULL CONSTRAINT ck_prices_amount CHECK (amount_minor >= 0),
    currency varchar(3) NOT NULL DEFAULT 'MXN',
    PRIMARY KEY (event_id, zone_id),
    FOREIGN KEY (venue_id, zone_id) REFERENCES zones (venue_id, zone_id)
);
CREATE TABLE outbox (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE,
    type varchar(100) NOT NULL,
    envelope jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX ix_outbox_pending ON outbox (id) WHERE published_at IS NULL;
CREATE TABLE processed_messages (
    consumer varchar(100) NOT NULL,
    event_id uuid NOT NULL,
    type varchar(100) NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer, event_id)
);
"""


def upgrade() -> None:
    op.execute(TABLES)


def downgrade() -> None:
    op.execute("DROP TABLE processed_messages, outbox, event_zone_prices, events, zones, venues, cities")
