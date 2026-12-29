# Work plan — Ticket sale and virtual queue (TicketGuard)

> Closed plan of phases 0 to 6. The current plan is [`work-plan.md`](work-plan.md).

Based on the *Software Architecture Document v1.5* (`docs/SAD-v1.5.pdf`) and on the decisions of `docs/decisions.md`. It covers
the complete journey from the moment the user enters the waiting queue of an event until they receive their named tickets.

---

## 1. Parts of the SAD that belong to this section

### 1.1 Services and infrastructure

| Component | Role in this section | References in the SAD |
|---|---|---|
| **queue-service** + redis-queue (AOF) | Virtual queue, admission with rate and cap, admission pass | 2.2, R8, R10, ADR-03, 4.4 |
| **reservation-service** + reservation_db (event stack) | Inventory per seat, 10 min hold, beneficiaries, checkout, confirmation, tickets, expiry, reconciliation | 2.2, 2.3, R3, R6, R7, R9–R11, ADR-01, 02, 07, 08 |
| **payment-service** + payment_db | Idempotent simulated charge, query by key, refund of late payments | 2.2, 3.2, ADR-07 |
| **psp-sim** | Simulated payment provider, 70 % approved / 30 % declined, 100–500 ms delay, injectable failures | 3.2 |
| **rabbitmq** + outbox / processed_messages | Asynchronous events with at-least-once delivery | 3.4, ADR-06 |
| **api-gateway** and **event gateway** (Traefik) | Routes `/v1/queues` → queue; `/v1/holds`, `/v1/orders`, `/v1/tickets/{id}` by `X-Event-ID` → event stack; limit per account | 2.4, 4.2, ADR-13 |

### 1.2 Use cases
UC07 Join the queue · UC08 Query state / leave · UC09 Choose and hold seats · UC10 Assign friends · UC11 Pay · UC12 Query order · UC13 See my tickets · UC15 Cancel hold · UC21 Expire holds (job) · UC22 Reconcile uncertain payments (job).

### 1.3 Rules and invariants
- **Rules:** R2 (only verified accounts), R3 (1 ticket per person and event), R6 (beneficiaries), R7 (1–6 adjacent seats, all or nothing), R8 (queue), R9 (10 min hold, +120 s while paying), R10 (3 failed attempts), R11 (sale only with a successful payment).
- **Invariants:** I1 (single conditional UPDATE per seat), I2 (table `claims`), I3 (1 active reservation per buyer), I4 (a payment confirms only once), I5 (the reservation leaves ACTIVE/PAYING exactly once).
- **State machines (2.3):** Seat, Reservation, Order, Payment, Ticket, Queue entry, Attempts.

### 1.4 Contracts
- **API (3.2):** `POST/GET/DELETE /v1/queues/{eventId}/entries[/{id}]`; `POST/GET/DELETE /v1/holds`, `POST /v1/holds/{id}/checkout`, `GET /v1/orders/{id}`, `GET /v1/tickets`; `/internal/v1/payments*`; `/psp/charges`, `/psp/admin/faults`.
- **Conventions (3.1):** `Idempotency-Key` (24 h), `X-Admission-Pass`, `X-Event-ID`, RFC 9457 errors, 429/503 with `Retry-After`, `503 queue_full`.
- **Messages (3.4 + decisions):** consumes `event.published`, `event.status_changed`, `friendship.*`; produces/consumes `admission.granted`, `admission.ended`, `hold.created`, `hold.closed`, `payment.completed`, `availability.changed`, `availability.snapshot`, `ticket.issued`.

### 1.5 Sequences, targets and experiments
- **Sequences:** S1 (successful flow), S2 (uncertain payment), S3 (last seat + lost answer), S5 (declined payment and 3 attempts); of S4 only the cases of reservation, payment and queue down.
- **Targets:** M2, M3, M5, M6, M8, M12, M14, M15, M16, M17.
- **Experiments:** E1, E2 (queue and hold phases), E3 (a, b, d), E6.

### 1.6 Outside this section (only simulated or consumed)
Catalogue and availability cache, auth, profile, ticket cancellation (UC14), event cancellation (UC19, except reacting to `CANCELLED`), manager dashboard and settling of the event (real context).

---

## 2. Decisions

The contradictions of the SAD are resolved in `docs/decisions.md` (D1–D6). Summary: queue publishes `admission.*` (D1); outbox in a Redis Stream (D2); the cap counts active passes (D3); reservation cuts the pass at the 3rd attempt and `hold.created` + `inactive_expires_at` are used as the common deadline (D4); one active entry per user, joining again at the end from a final state (D5); `hold.*` carries `pass_id` and queue only applies those of the valid pass (D6).

---

## 3. Plan by phases

Phases 1 and 2 can be developed in parallel once phase 0 is closed. Each phase ends with a verifiable milestone.

### Phase 0 — Common base and contracts
**Goal:** nobody is blocked by another service or by another section of the project.

- [x] OpenAPI 3.1 in `contracts/openapi/ticketguard-v1.yaml` with the routes of queue, reservation and payment.
- [x] Versioned JSON schemas of the messages (common envelope + `data`) in `contracts/events/`.
- [x] Shared library `libs/ticketguard-common`: JWT payload (user_id, role, verified, exp), problem+json errors, `X-Request-ID`/`correlation_id` middleware, JSON logs, Prometheus metrics, outbox relay and consumer with `processed_messages` + retries at 1 s/5 s/30 s + DLQ.
- [x] Compose skeleton: *platform* stack (rabbitmq, redis-queue, queue-service, payment-service, payment_db, psp-sim, api-gateway) and *event* stack (event gateway, reservation-service ×2, reservation_db), networks `app`, `event`, `link` and private data networks.
- [x] **Stubs** of the other sections: script that publishes `event.published` (layout with zones, rows, seats and prices; `sale_opens_at`) and `friendship.created` (with `since` > 24 h before the opening); generator of test JWTs.
- [x] Minimal seed: 1 class C event (1,000 seats), 1 class B event (5,000), users with friends.

**Milestone H0 (verified with `scripts/verify_h0.sh`):** `docker compose up` of both stacks with green health checks; a stub message crosses rabbitmq and is recorded in `processed_messages`.

### Phase 1 — queue-service (virtual queue)
**Model in Redis (per event):** see `docs/design-1-queue.md`.

**Tasks:**
- [x] Consume `event.published` (prepares the queue; opens 15 min before `sale_opens_at`, configurable) and `event.status_changed` (ON_SALE starts the admission, PAUSED stops it, CANCELLED closes the queue and ends every pass).
- [x] `POST /v1/queues/{eventId}/entries`: atomic Lua script. If there is an active entry → 200 with the same entry (refresh or another device); from a final state → new entry at the end (D5); if `3×capacity` was reached → `503 queue_full` with `Retry-After`; if the queue is not open → `409 queue_not_open`; otherwise → 202 with `entry_id`, `position`, `poll_after`. Direct entry if nobody is waiting. Reject accounts without `verified` (R2).
- [x] `GET .../entries/{id}`: position (`ZRANK`), state and adaptive `poll_after` from 2 to 10 s (longer the further back); with ADMITTED it includes `admission_pass` and its expiry. 404 if not the owner.
- [x] `DELETE .../entries/{id}`: WAITING→LEFT or ADMITTED→DONE; publishes `admission.ended (LEFT)`.
- [x] **Admission worker** (a single active instance, with a lock in Redis): each tick admits `min(rate×Δt, cap − active_passes)` users from the front (D3); creates an opaque pass (128 random bits, bound to user+event); publishes `admission.granted` with `inactive_expires_at`.
- [x] Consume `hold.created` (only of the valid pass, D6): marks the pass in use and stops the inactivity timer (D4b).
- [x] Expiry by inactivity: ADMITTED without `hold.created` at `inactive_expires_at + 30 s` → EXPIRED, `admission.ended (INACTIVE)`.
- [x] Consume `hold.closed` (ignore if `pass_id` is not the valid one, D6): with PAID or `attempts = 3` → DONE and `admission.ended`; otherwise the pass stays valid.
- [x] Outbox on a Redis Stream + relay (D2).
- [x] Static page "the queue is full, try again in a few minutes" (`/queue-full.html`, nginx behind Traefik).
- [x] Metrics: `queue_length`, `queue_full_total`, `admitted_users`, real admission rate.

**Milestone H1 (verified with `bash scripts/run.sh verify-h1`):** with 3,000 simulated users in a class C event, nobody has two entries, the position is kept on refresh, the admission never exceeds the rate or the cap, and user 3,001 receives `queue_full` (M14, M15).

### Phase 2 — reservation-service: seat holds
**Schema (Alembic):** see `docs/design-2-reservation.md`.

**Tasks:**
- [x] Consumers: `event.published` (creates seats idempotently), `event.status_changed`, `friendship.created/removed`, `admission.granted/ended`.
- [x] `POST /v1/holds`, in this exact order:
  1. Idempotency: same key and same body → original answer with `Idempotent-Replayed: true`; same key with another body → `422 idempotency_key_reuse`.
  2. `X-Event-ID` matches the body (`422 event_mismatch`).
  3. Valid pass in `admissions` (`403 invalid_admission_pass`; `admission_not_ready` if the message has not arrived; `admission_expired` if it is the first hold and `inactive_expires_at` has passed; `attempts_exhausted` if `attempts = 3`).
  4. Sale ON_SALE (`409 sale_not_open`).
  5. 1–6 seats, same zone and row, adjacent (`422 seats_not_contiguous`).
  6. Each beneficiary is the buyer or a friend with `since ≤ sale_opens_at − 24 h` (`422 invalid_beneficiary`).
  7. **One transaction:** INSERT reservation (if it clashes with I3 → 200 with the existing reservation, or `409 already_has_ticket` if it is confirmed) → INSERT `claims` per beneficiary (`409 beneficiary_already_has_ticket`) → `UPDATE seats SET status='HELD' WHERE event_id=? AND seat_id IN (...) AND status='FREE'`; if affected rows ≠ N → ROLLBACK and `409 seats_unavailable` → outbox `hold.created` and note of the availability → store the idempotent answer. `lock_timeout` 500 ms, `statement_timeout` 2 s.
- [x] `GET /v1/holds/{id}` and `GET /v1/holds?event_id=&status=active` (recovery after a lost answer, S3).
- [x] `DELETE /v1/holds/{id}`: ACTIVE→CANCELLED, frees seats and claims, adds an attempt, `hold.closed (CANCELLED_BY_USER)`.
- [x] **Expiry sweep** every ≤ 5 s: `SELECT ... FOR UPDATE SKIP LOCKED` on expired ACTIVE → EXPIRED with a conditional UPDATE (I5), frees, adds an attempt, `hold.closed (EXPIRED)`.
- [x] Counter of attempts (R10, D4a): only EXPIRED, CANCELLED_BY_USER and PAYMENT_DECLINED count; on reaching 3 the pass becomes invalid locally in the same transaction.
- [x] Publishing of availability: `availability.changed` grouped by zone every 1 s with a monotonic `version`; `availability.snapshot` on start.
- [x] Failure of the hold itself (timeout, own 5xx): full rollback and it does not count as an attempt (R9).

**Milestone H2 (verified with `bash scripts/verify_h2.sh`):** 200 simultaneous requests for the same block of 6 → exactly one 201; 200 random requests on 10 free seats → no overlap; retries with the same key → a single reservation (M5, M6; E1 a, b, c). Seats free ≤ 15 s after expiring (M8).

### Phase 3 — Checkout, payment and confirmation
**psp-sim**
- [x] `POST /psp/charges`: random delay 100–500 ms, 70 % approved / 30 % declined.
- [x] `POST /psp/admin/faults`: delay range, approval rate, slow and down modes.

**payment-service**
- [x] Table `payments` with a unique idempotency key (`order_id`); `POST /internal/v1/payments` (201 new, 200 repeated), adapter with a 1 s timeout → FAILED `psp_timeout` or PENDING.
- [x] `GET /internal/v1/payments/{id}` and `?idempotency_key=` (404 if it does not exist).
- [x] Idempotent `POST /internal/v1/payments/{id}/refunds`.
- [x] Outbox `payment.completed`; service token with scope `payments:write`.

**reservation-service: checkout**
- [x] `POST /v1/holds/{id}/checkout` (with `Idempotency-Key`): ACTIVE→PAYING, `expires_at` + max. 120 s, order PENDING_PAYMENT.
- [x] Call to payment: 1.2 s timeout (IMP-25), 2 retries (200 ms and 400 ms) with the same key; circuit breaker (opens with 5 failures in 10 s, 30 s open, 1 probe) → `503 payment_unavailable`.
- [x] Results: SUCCEEDED → confirmation → 200 PAID; FAILED (declined) → PAYMENT_DECLINED, frees seats and claims, adds an attempt, `hold.closed`, `402 payment_declined` with `attempts_left`; no answer → PAYMENT_UNCERTAIN, seats stay HELD, `202` with `retry_after: 5`.
- [x] **Confirmation transaction** (triggered by the synchronous answer or by `payment.completed`, whichever comes first; the second is dropped by I4): HELD→SOLD, one ticket per beneficiary (partial unique index of the active ticket per seat), reservation CONFIRMED, order PAID, outbox `ticket.issued`, `hold.closed (PAID)` and `availability.changed`.
- [x] **Reconciler** every 10 s for at most 120 s: query by `idempotency_key` → PAID / PAYMENT_FAILED / EXPIRED_UNPAID (frees seats).
- [x] Compensation: a success that arrives for an EXPIRED_UNPAID order → idempotent refund (S2 step 7).
- [x] `GET /v1/orders/{id}` (never shows success before PAID) and `GET /v1/tickets?role=holder|buyer`.

**Milestone H3 (verified with `bash scripts/verify_h3.sh`):** complete S1 flow; repeated declined payments return the user to the end of the queue at the 3rd attempt (S5, E6); with a slow psp-sim the order stays UNCERTAIN and is resolved in ≤ 120 s, with a refund of the late success (S2, M12, E3 a).

### Phase 4 — Integration at the edge and web client
- [x] api-gateway: `/v1/queues` → queue-service; `/v1/holds`, `/v1/orders`, `/v1/tickets/{id}` + `X-Event-ID` → event gateway over the `link` network; stricter limit per account in `POST /v1/holds`; active health checks.
- [x] event gateway: round robin of reservation ×2, `503 service_unavailable` + `Retry-After: 10` without a healthy backend.
- [x] `/health/live` and `/health/ready` in the three services (reservation does not depend on the broker to be *ready*).
- [x] "Sale opening" dashboard in Grafana: `queue_length`, `admitted_users`, `holds_active`, `seats_sold`, `attempts_exhausted_total`, `breaker_state`, `outbox_lag`, `dlq_depth`, p95 by route.
- [x] Web client (HTML+JS without a framework): waiting screen with position and polling as `poll_after` says; seat map with a selection of 1–6 adjacent seats assigned to the buyer or a friend; countdown of the hold; checkout; query of an uncertain order; "my tickets".

**Milestone H4 (verified with `bash scripts/verify_h4.sh`):** a real user completes the flow from the browser through Traefik → api-gateway → event gateway; with reservation stopped, the purchase answers 503 at once (S4).

### Phase 5 — Validation and experiments
- [x] Unit tests: contiguity, validation of beneficiaries, state machines (illegal transitions rejected), computation of `poll_after`.
- [x] Integration tests with real PostgreSQL/Redis/RabbitMQ: duplicated messages, reversed order of events, idempotent retries.
- [x] SQL query of invariants (seats with > 1 active ticket, people with > 1 ticket per event, SOLD > capacity, HELD after expiring).
- [x] Locust: **E1** (a–e), **E2** queue and hold phases (1,000 polls/s, 80 holds/s offered, 50 admitted, 25 payments/s; reservation ×1 and ×2; with and without cap), **E3** (a, b, d), **E6** (hold shortened to 30 s).
- [x] Record of the environment and results against M2, M3, M5, M6, M8, M12, M14–M17.

**Milestone H5 (met on 2026-12-07):** report of results of this section ready for the final delivery (`docs/results.md`).

### Phase 6 — auth-service and demo ready to use
- [x] auth-service (UC03–UC05, SAD 3.2, 4.5, ADR-14): registration, login, refresh with rotation, password recovery and change, `/.well-known/jwks.json`; Argon2id; access 15 min, refresh 7 days; its own `auth_db` on a private network; `user.registered` through the outbox; mails to the log; 429 in login and recovery.
- [x] queue and reservation kept reading the JWT without verifying the signature (changed later by M11); the token generator stays for the load tests.
- [x] Web client: registration, login, password recovery and change; automatic renewal of the access token; name and logout in the header; back to login if the refresh token expires.
- [x] Automatic seeder (accounts, manager, 30-day friendships, 3 events with relative openings) and data reset.
- [x] `start.cmd`, `stop.cmd`, `reset-data.cmd` and README.
- [x] M20: p95 of login ≤ 500 ms at 20 logins/s (`bash tests/load/run.sh e20`): 134, 131 and 143 ms in 3 runs.

**Milestone H6 (verified with `bash scripts/verify_h6.sh`):** from the browser, a new account registers and buys; the session is renewed without interruption; an unverified account does not enter the queue (R2).

---

## 4. Dependencies and parallel work

```
H0 ──┬── Phase 1 (queue) ────────────┐
     └── Phase 2 (holds) ── Phase 3 ─┴── Phase 4 ── Phase 5
              (psp-sim and payment-service can start together with Phase 2)
```

| Front | Content |
|---|---|
| A — Queue | All of Phase 1, full-queue page, waiting screen of the client |
| B — Inventory and holds | All of Phase 2, SQL query of invariants, E1 a–c |
| C — Payment | psp-sim, payment-service, checkout, confirmation, reconciler (Phase 3), E3 a |
| D — Platform and integration | Phase 0 (common library, Compose, stubs, seed), gateways, observability, seats/checkout client, Locust E2/E6 |

Synchronisation points: closing of the contracts (H0), integration queue↔reservation through `admission.*`, `hold.created` and `hold.closed` (before H2), integration reservation↔payment (H3).

## 5. Main risks

| Risk | Mitigation |
|---|---|
| reservation_db as the bottleneck of the holds (expected in E2) | Cap of passes, short `lock_timeout`, pool of 20 connections, indexes on (event_id, status) |
| Race between the arrival of `admission.granted` and the first hold | `403 admission_not_ready` with a retry after 1 s |
| Loss of redis-queue's state | AOF; limit accepted in ADR-03; document joining again |
| Duplicated admission worker with several instances | Lock with expiry in Redis; checked inside each tick |
| Out-of-order messages | Idempotent confirmation by `order_id` and conditional UPDATE on the state (I4, I5) |
