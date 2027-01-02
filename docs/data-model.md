# Data model

Generated from the running databases by `bash scripts/data-model.sh`: do not edit by hand; run it again
after adding a migration. Each service owns its database (ADR-05): there are no foreign keys between
services, only identifiers carried by messages (for example `event_id`, `user_id`).

To browse the contents: `db-viewer.cmd` (Windows) or `bash deploy/dev-tools/up.sh` (development only).

Every relational service also has `outbox` (messages waiting to be published, written in the same
transaction as the change) and, if it consumes messages, `processed_messages` (deduplication).

## catalog-service

Store: `catalog-db`. Cities, venues with their seat layout, events and their prices.

```mermaid
erDiagram
    cities {
        varchar32 id PK
        varchar100 name
        varchar2 country
    }
    event_zone_prices {
        uuid event_id PK,FK
        varchar64 zone_id PK,FK
        uuid venue_id FK
        bigint amount_minor
        varchar3 currency
    }
    events {
        uuid id PK
        uuid owner_id
        uuid venue_id FK,UK
        varchar200 title
        date event_date UK
        timestamptz starts_at
        timestamptz sale_opens_at
        timestamptz queue_opens_at "nullable"
        varchar20 status
        integer cancellation_window_hours
        jsonb blocked_seats
        timestamptz created_at
        timestamptz updated_at
        varchar20 genre
        varchar80 city_name "nullable"
    }
    venues {
        uuid id PK
        varchar32 city_id FK
        varchar150 name
        varchar1 venue_class
        varchar20 shape
        integer capacity
        jsonb plan
    }
    zones {
        uuid venue_id PK,FK
        varchar64 zone_id PK
        varchar100 name
        integer position
        integer seat_count
        bigint default_price_minor
        jsonb layout
    }
    outbox {
        bigint id PK
        uuid event_id UK
        varchar100 type
        jsonb envelope
        timestamptz created_at
        timestamptz published_at "nullable"
    }
    processed_messages {
        varchar100 consumer PK
        uuid event_id PK
        varchar100 type
        timestamptz processed_at
    }
    events ||--o{ event_zone_prices : "event_id"
    zones ||--o{ event_zone_prices : "venue_id, zone_id"
    venues ||--o{ events : "venue_id"
    cities ||--o{ venues : "city_id"
    venues ||--o{ zones : "venue_id"
```

Composite unique constraints: `events`: (venue_id, event_date).

## profile-service

Store: `profile-db`. Personal data, friendships and friend requests (R4, R5).

```mermaid
erDiagram
    friend_requests {
        uuid request_id PK
        uuid sender_id FK
        text recipient_email
        uuid recipient_id FK "nullable"
        varchar20 status
        timestamptz expires_at
        timestamptz created_at
    }
    friendships {
        uuid friendship_id PK
        uuid user_a_id FK,UK
        uuid user_b_id FK,UK
        timestamptz since
    }
    profiles {
        uuid user_id PK
        text email UK
        text name "nullable"
        text phone "nullable"
        text city "nullable"
        timestamptz created_at
        timestamptz updated_at
    }
    outbox {
        bigint id PK
        uuid event_id UK
        varchar100 type
        jsonb envelope
        timestamptz created_at
        timestamptz published_at "nullable"
    }
    processed_messages {
        varchar100 consumer PK
        uuid event_id PK
        varchar100 type
        timestamptz processed_at
    }
    profiles ||--o{ friend_requests : "recipient_id"
    profiles ||--o{ friend_requests : "sender_id"
    profiles ||--o{ friendships : "user_a_id"
    profiles ||--o{ friendships : "user_b_id"
```

Composite unique constraints: `friendships`: (user_a_id, user_b_id).

## auth-service

Store: `auth-db`. Accounts, refresh tokens, password resets and signing keys.

```mermaid
erDiagram
    accounts {
        uuid id PK
        varchar254 email UK
        varchar255 password_hash
        varchar10 role
        timestamptz verified_at "nullable"
        timestamptz identity_verified_at "nullable, simulated check (IMP-59)"
        timestamptz created_at
        timestamptz password_changed_at
    }
    password_resets {
        char64 token_hash PK
        uuid account_id FK
        timestamptz created_at
        timestamptz expires_at
        timestamptz used_at "nullable"
    }
    refresh_tokens {
        uuid id PK
        uuid account_id FK
        uuid family_id
        char64 token_hash UK
        timestamptz created_at
        timestamptz expires_at
        timestamptz used_at "nullable"
        timestamptz revoked_at "nullable"
    }
    signing_keys {
        varchar64 kid PK
        text private_pem
        jsonb public_jwk
        timestamptz created_at
    }
    outbox {
        bigint id PK
        uuid event_id UK
        varchar100 type
        jsonb envelope
        timestamptz created_at
        timestamptz published_at "nullable"
    }
    accounts ||--o{ password_resets : "account_id"
    accounts ||--o{ refresh_tokens : "account_id"
```

## reservation-service

Store: `reservation-db (event stack)`. Seats, holds, orders and tickets: the allocation invariants I1–I5 live here.

```mermaid
erDiagram
    admissions {
        varchar64 pass_id PK
        uuid event_id
        uuid user_id
        varchar10 status
        timestamptz inactive_expires_at "nullable"
        varchar30 ended_reason "nullable"
    }
    attempts {
        uuid event_id PK
        uuid user_id PK
        varchar64 pass_id PK,FK
        integer count
    }
    availability_changes {
        bigint id PK
        uuid event_id
        varchar64 zone_id
    }
    claims {
        uuid event_id PK
        uuid user_id PK
        uuid reservation_id FK
    }
    events {
        uuid event_id PK
        uuid owner_id "nullable"
        varchar20 sale_status
        timestamptz sale_opens_at
        timestamptz starts_at "nullable"
        timestamptz published_at "nullable"
        timestamptz status_at "nullable"
        timestamptz opens_src
        integer cancellation_window_hours
        boolean sold_out
    }
    identity_checks {
        uuid user_id PK
        boolean verified
        timestamptz changed_at
    }
    friend_links {
        uuid user_id PK
        uuid friend_id PK
        timestamptz since
        boolean active
        timestamptz changed_at
    }
    idempotency_keys {
        uuid user_id PK
        uuid key PK
        char64 request_hash
        integer status "nullable"
        json response "nullable"
        timestamptz created_at
    }
    orders {
        uuid id PK
        uuid reservation_id FK,UK
        uuid event_id FK
        uuid buyer_id
        varchar20 status
        bigint total_minor
        timestamptz created_at
        timestamptz uncertain_at "nullable"
        timestamptz resolved_at "nullable"
        timestamptz next_check_at
        uuid payment_id "nullable"
        varchar10 refund_status "nullable"
        timestamptz refund_next_at "nullable"
    }
    reservation_seats {
        uuid reservation_id PK,FK
        uuid event_id FK
        varchar64 seat_id PK,FK
        uuid beneficiary_id
        bigint price_minor "nullable"
    }
    reservations {
        uuid id PK
        uuid event_id FK
        uuid buyer_id
        varchar64 pass_id FK
        varchar20 status
        bigint total_minor
        timestamptz created_at
        timestamptz expires_at
        timestamptz closed_at "nullable"
        varchar30 close_reason "nullable"
        boolean active_buyer
    }
    seats {
        uuid event_id PK,FK
        varchar64 seat_id PK
        varchar64 zone_id FK
        varchar64 row_id
        integer number
        bigint price_minor
        varchar10 status
    }
    tickets {
        uuid id PK
        uuid event_id FK
        varchar64 seat_id FK
        uuid order_id FK
        uuid holder_id
        uuid payer_id
        varchar10 status
        timestamptz issued_at
        timestamptz cancelled_at "nullable"
        varchar20 cancellation_reason "nullable"
        bigint refund_minor "nullable"
    }
    zones {
        uuid event_id PK,FK
        varchar64 zone_id PK
        bigint version
        timestamptz priced_at "nullable"
        timestamptz announced_at "nullable"
    }
    outbox {
        bigint id PK
        uuid event_id UK
        varchar100 type
        jsonb envelope
        timestamptz created_at
        timestamptz published_at "nullable"
    }
    processed_messages {
        varchar100 consumer PK
        uuid event_id PK
        varchar100 type
        timestamptz processed_at
    }
    admissions ||--o{ attempts : "pass_id"
    reservations ||--o{ claims : "reservation_id"
    events ||--o{ orders : "event_id"
    reservations ||--o{ orders : "reservation_id"
    reservations ||--o{ reservation_seats : "reservation_id"
    seats ||--o{ reservation_seats : "event_id, seat_id"
    admissions ||--o{ reservations : "pass_id"
    events ||--o{ reservations : "event_id"
    zones ||--o{ seats : "event_id, zone_id"
    orders ||--o{ tickets : "order_id"
    seats ||--o{ tickets : "event_id, seat_id"
    events ||--o{ zones : "event_id"
```

## payment-service

Store: `payment-db`. Charges and refunds, idempotent by key.

```mermaid
erDiagram
    payments {
        uuid id PK
        uuid order_id UK
        char64 request_hash
        varchar10 status
        bigint amount_minor
        varchar20 failure_code "nullable"
        varchar128 correlation_id
        timestamptz created_at
        timestamptz completed_at "nullable"
        timestamptz refunded_at "nullable"
        timestamptz next_check_at
    }
    refunds {
        uuid id PK
        uuid payment_id FK
        uuid ticket_id UK
        bigint amount_minor
        varchar30 reason
        timestamptz created_at
    }
    outbox {
        bigint id PK
        uuid event_id UK
        varchar100 type
        jsonb envelope
        timestamptz created_at
        timestamptz published_at "nullable"
    }
    processed_messages {
        varchar100 consumer PK
        uuid event_id PK
        varchar100 type
        timestamptz processed_at
    }
    payments ||--o{ refunds : "payment_id"
```

## Redis stores

Not relational, so not generated: kept by hand from the code.

**redis-queue** (queue-service, AOF persistence). `{e}` is an event id, `{u}` a user id.

| Key | Type | Content |
|---|---|---|
| `q:events` | set | Events with an open queue (the admission worker walks it) |
| `q:{e}:meta` | hash | Capacity, entry limit (3× capacity, R8), sale opening, sale status, admission rate and tokens |
| `q:{e}:waiting` | sorted set | Users waiting, scored by arrival sequence (position = rank) |
| `q:{e}:entry:{u}` | hash | The user's entry: id, status, pass, joined/ended time and reason |
| `q:{e}:admitted` | set | Users holding an admission pass |
| `q:{e}:inactive` | sorted set | Admitted users by inactivity deadline (D4b) |
| `q:{e}:recent` | sorted set | Passes ended in the last second (admission rate) |
| `q:{e}:buyers`, `q:{e}:tickets` | set, hash | Users who bought; holder of each ticket (friends shown in the queue) |
| `q:friends:{u}` | sorted set | Friends of a user, scored by friendship date (R4: 24 h rule) |
| `q:outbox` | stream | Messages to publish, written by the same Lua script as the change |
| `q:admission:lock` | string | Lock so only one worker admits at a time |

**redis-cache** (catalog-service, no persistence, LRU). Read view of availability, rebuilt from messages.

| Key | Type | Content |
|---|---|---|
| `availability:{e}` | hash | One field per zone: JSON with available, held, sold, version and `as_of`; only newer versions replace it |
| `availability-seats:{e}` | hash | One field per zone: JSON with the held and sold seats and `as_of`, for the public seat map |
