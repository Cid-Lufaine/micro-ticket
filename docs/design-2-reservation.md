# Design — reservation-service (Phase 2: seat holds)

## Schema

| Table | Key | Notes |
|---|---|---|
| `events` | event_id | sale status, `sale_opens_at`; accepts `status_changed` before `published` |
| `zones` | event_id, zone_id | monotonic `version` of the availability |
| `seats` | event_id, seat_id | zone, row, number, price, FREE/HELD/SOLD; index (event_id, zone_id, status) |
| `admissions` | pass_id | copy of `admission.*` (D1); ENDED is final even if it arrives before `granted` |
| `attempts` | event_id, user_id, pass_id | failed attempts of the pass (R10, D4a) |
| `reservations` | id | partial unique (event_id, buyer_id) in ACTIVE/PAYING/CONFIRMED with `active_buyer` (I3); it becomes false when every ticket is cancelled (IMP-57) |
| `reservation_seats` | reservation_id, seat_id | beneficiary per seat |
| `claims` | event_id, user_id | one person, one seat (I2) |
| `friend_links` | user_id < friend_id | one row per pair; the most recent message wins |
| `idempotency_keys` | user_id, key | hash of the body and answer; 24 h |
| `availability_changes` | id | zones waiting to be published (IMP-16) |

## Hold transaction (READ COMMITTED)

1. INSERT into `idempotency_keys`: two requests with the same key wait for one another.
2. Compare `X-Event-ID`.
3. `SELECT admissions FOR NO KEY UPDATE`; then attempts, first hold and server time.
4. Sale status. 5. Contiguity. 6. Beneficiaries.
7. INSERT reservation `ON CONFLICT DO NOTHING` (I3) → ordered INSERT of claims (I2) → a single `UPDATE seats` on the free
   seats, all or nothing (I1) → `reservation_seats`, `availability_changes`, outbox `hold.created`, idempotent answer. Any
   error undoes everything.

## Closing transaction (cancel, expire; Phase 3: payment)

Pass `FOR NO KEY UPDATE` → conditional UPDATE of the reservation (I5) → attempts → delete claims → free seats →
`availability_changes` and `hold.closed`.

The lock on the pass prevents a request that read `attempts = 2` from holding after the third closing.

## Lock order

key → pass → reservation → claims (by user) → seats (by id). The closing never waits for claims or seats (its own belong to
nobody else) and the sweeper uses `SKIP LOCKED`, so there are no cycles. A seat that is not free is not locked: the loser
receives 409 as soon as the winner commits.

## Background tasks (in the worker since M16)

| Task | Coordination |
|---|---|
| Expiry sweep, ≤ 5 s | `SKIP LOCKED`, batches of 100 until empty |
| Availability, 1 s; snapshot on start | advisory lock |
| Outbox relay and consumer | `SKIP LOCKED`; `processed_messages` |

Connections per instance (20 in total, SAD 4.4): 15 for the API and 5 for the background tasks.

## Check of H2

`bash scripts/verify_h2.sh`: black box through api-gateway and RabbitMQ with times shortened by configuration (restored at the
end) and, finally, `tests/invariants/holds.sql`.
