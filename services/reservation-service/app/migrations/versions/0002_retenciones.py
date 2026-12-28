"""Retención de asientos (Fase 2)."""
from alembic import op

revision = "0002"
down_revision = "0001"

TABLES = """
CREATE TABLE events (
    event_id uuid PRIMARY KEY,
    owner_id uuid,
    sale_status varchar(20) NOT NULL DEFAULT 'DRAFT' CONSTRAINT ck_events_status
        CHECK (sale_status IN ('DRAFT','ON_SALE','PAUSED','CANCELLED','CLOSED')),
    sale_opens_at timestamptz NOT NULL,
    starts_at timestamptz,
    published_at timestamptz,
    status_at timestamptz,
    opens_src timestamptz NOT NULL
);
CREATE TABLE zones (
    event_id uuid NOT NULL REFERENCES events,
    zone_id varchar(64) NOT NULL,
    version bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, zone_id)
);
CREATE TABLE seats (
    event_id uuid NOT NULL,
    seat_id varchar(64) NOT NULL,
    zone_id varchar(64) NOT NULL,
    row_id varchar(64) NOT NULL,
    number integer NOT NULL,
    price_minor bigint NOT NULL CONSTRAINT ck_seats_price CHECK (price_minor >= 0),
    status varchar(10) NOT NULL DEFAULT 'FREE'
        CONSTRAINT ck_seats_status CHECK (status IN ('FREE','HELD','SOLD')),
    PRIMARY KEY (event_id, seat_id),
    FOREIGN KEY (event_id, zone_id) REFERENCES zones
);
CREATE INDEX ix_seats_zone_status ON seats (event_id, zone_id, status);
CREATE TABLE admissions (
    pass_id varchar(64) PRIMARY KEY,
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    status varchar(10) NOT NULL
        CONSTRAINT ck_admissions_status CHECK (status IN ('GRANTED','ENDED')),
    inactive_expires_at timestamptz,
    ended_reason varchar(30),
    CONSTRAINT ck_admissions_limit CHECK (status = 'ENDED' OR inactive_expires_at IS NOT NULL)
);
CREATE TABLE attempts (
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    pass_id varchar(64) NOT NULL REFERENCES admissions,
    count integer NOT NULL CONSTRAINT ck_attempts_count CHECK (count > 0),
    PRIMARY KEY (event_id, user_id, pass_id)
);
CREATE TABLE reservations (
    id uuid PRIMARY KEY,
    event_id uuid NOT NULL REFERENCES events,
    buyer_id uuid NOT NULL,
    pass_id varchar(64) NOT NULL REFERENCES admissions,
    status varchar(20) NOT NULL CONSTRAINT ck_reservations_status CHECK (status IN
        ('ACTIVE','PAYING','CONFIRMED','EXPIRED','CANCELLED','PAYMENT_DECLINED')),
    total_minor bigint NOT NULL,
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    closed_at timestamptz
);
-- I3
CREATE UNIQUE INDEX uq_reservations_live ON reservations (event_id, buyer_id)
    WHERE status IN ('ACTIVE','PAYING','CONFIRMED');
CREATE INDEX ix_reservations_buyer ON reservations (event_id, buyer_id, created_at, id);
CREATE INDEX ix_reservations_pass ON reservations (pass_id);
CREATE INDEX ix_reservations_expiry ON reservations (expires_at) WHERE status = 'ACTIVE';
CREATE TABLE reservation_seats (
    reservation_id uuid NOT NULL REFERENCES reservations,
    event_id uuid NOT NULL,
    seat_id varchar(64) NOT NULL,
    beneficiary_id uuid NOT NULL,
    PRIMARY KEY (reservation_id, seat_id),
    FOREIGN KEY (event_id, seat_id) REFERENCES seats
);
CREATE INDEX ix_reservation_seats_seat ON reservation_seats (event_id, seat_id);
-- I2
CREATE TABLE claims (
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    reservation_id uuid NOT NULL REFERENCES reservations,
    PRIMARY KEY (event_id, user_id)
);
CREATE INDEX ix_claims_reservation ON claims (reservation_id);
CREATE TABLE friend_links (
    user_id uuid NOT NULL,
    friend_id uuid NOT NULL,
    since timestamptz NOT NULL,
    active boolean NOT NULL,
    changed_at timestamptz NOT NULL,
    PRIMARY KEY (user_id, friend_id),
    CONSTRAINT ck_friend_links_pair CHECK (user_id < friend_id)
);
CREATE INDEX ix_friend_links_friend ON friend_links (friend_id);
CREATE TABLE idempotency_keys (
    user_id uuid NOT NULL,
    key uuid NOT NULL,
    request_hash char(64) NOT NULL,
    status integer,
    response json,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);
CREATE INDEX ix_idempotency_created ON idempotency_keys (created_at);
CREATE TABLE availability_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id uuid NOT NULL,
    zone_id varchar(64) NOT NULL
);
"""
NAMES = ("availability_changes", "idempotency_keys", "friend_links", "claims", "reservation_seats",
         "reservations", "attempts", "admissions", "seats", "zones", "events")


def upgrade() -> None:
    op.execute(TABLES)


def downgrade() -> None:
    for name in NAMES:
        op.drop_table(name)
