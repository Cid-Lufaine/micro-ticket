# Software Architecture Document — TicketGuard Event Ticketing Platform

> **Project:** TicketGuard — Project 01: Resource Reservation Platform  
> **Topic:** Event ticket sales  
> **Version:** 1.6 (2026-12-29): matches what was built. Differences from 1.5: section 7. The original is `SAD-v1.5.pdf`<br>
> **Group:** Miguel Enrique MENDOZA CHAVARRIA · Makoto MATHIOT · Mario Cesar VELEZ ZAMARRON · Tzyy Shyuan YANG

---

## 1. Context, Scope and Requirements

### 1.1 Domain and Usage Context

TicketGuard sells tickets for live events (concerts, theatre, sports) under an **anti-scalping policy**. The limited resource is a seat of a given event (`event_id`, `seat_id`): each seat can be sold once. It operates in **3 cities** (Mexico City, Monterrey, Guadalajara) with **4 venues per city** (12 in total). Venues and seat layouts are reference data loaded by a seed script.

The platform answers the scalping problem with three mechanisms:
- A **virtual queue** at sale opening
- A **limit of one ticket per person per event**
- **Named gifts** to previously registered friends (no transfer)

> **Terminology:** a user selects seats → they are *held* for 10 minutes → paying within that time turns the hold into a *sale*. "Reservation" in this document always means that temporary hold.

**Venue classes:**

| Class | Venue type (one per city) | Capacity |
|-------|-----------|----------|
| A | Grand stadium: 54 sections at 6 prices | 20,000 seats |
| A | Stadium | 5,448 seats |
| B | Auditorium | 1,945 seats |
| C | Theater | 900 seats |

### 1.2 Actors and Use Cases

| Actor | Description | Account required |
|-------|-------------|-----------------|
| Visitor | Browses catalogue, events, prices and availability | No |
| User | Verified visitor: joins queue, selects/pays seats, manages friends, views/cancels tickets | Yes (email verified) |
| Artist | Offers their own concerts, with the same permissions as a manager. Cannot buy or have friends (R17) | Yes, role artist |
| Manager | Creates events (own only): pause/resume sales, change zone prices, cancel event with 100% refund, view sales totals. Cannot close a sale | Yes, role manager |
| Operator | Reads metrics and logs | Local access only |

**Use case catalogue:**

| UC | Use case | Actor | Service | Key rule |
|----|----------|-------|---------|----------|
| UC01 | Browse catalogue and events | Visitor, User | catalog | R1; filters by city, venue class and date |
| UC02 | Check availability and seat map | Visitor, User | catalog | Copy at most 5 s old; indicative (M7) |
| UC03 | Register account | Visitor | auth | Unique email; verification assumed successful |
| UC04 | Recover password | Visitor | auth | Reset link assumed received (written to log) |
| UC05 | Log in | Visitor | auth | Access JWT 15 min, refresh token 7 days |
| UC06 | Manage friends | User | profile | R4, R5: up to 50; mutual acceptance |
| UC07 | Join virtual queue | User | queue | R8: one entry per user and event; max 3× capacity |
| UC08 | Check queue status or leave | User | queue | Polling interval set by server |
| UC09 | Select and hold seats | User | reservation | R7, R9: 1–6 contiguous seats, all or nothing, 10 min |
| UC10 | Assign friends to seats | User | reservation, profile | R6: each seat to buyer or friend |
| UC11 | Pay (checkout) | User | reservation, payment | R11; idempotent; simulated gateway |
| UC12 | Check order status | User | reservation | Resolves PAYMENT_UNCERTAIN |
| UC13 | View my tickets | User | reservation | As holder or as payer |
| UC14 | Cancel a ticket | User (holder) | reservation | R12: up to 48 h before the event |
| UC15 | Cancel hold | User | reservation | Releases held seats; counts as a failed attempt (R10) |
| UC16 | Create event | Manager | catalog | R13: one event per venue per day |
| UC17 | Pause or resume sale | Manager (owner) | catalog | R14: ON_SALE ⇄ PAUSED; pausing until 48 h before |
| UC18 | Change zone prices | Manager (owner) | catalog | R14: only while PAUSED or DRAFT |
| UC19 | Cancel event (100% refund) | Manager (owner) | catalog, reservation, payment | R15: every ticket refunded in full |
| UC20 | View own events and sales totals | Manager (owner) | catalog, reservation | Only own events; free/held/sold per zone |
| UC21 | Expire holds and release seats | Internal job | reservation | Seats FREE within 15 s (M8) |
| UC22 | Reconcile uncertain payments | Internal job | reservation, payment | Every 10 s, for at most 120 s |
| UC23 | View and edit my profile | User, Manager | profile | Name, phone, city |

### 1.3 Business Rules

| ID | Rule | Enforced by |
|----|------|------------|
| R1 | Catalogue, events and availability are public — no account needed | catalog (public routes) |
| R2 | Only verified accounts can act as Users (queue, hold, pay) | auth (verified flag in token), queue, reservation |
| R3 | One ticket per person per event: at most one held or sold seat per event per person | reservation (invariants I2, I3) |
| R4 | Each user: up to 50 friends; mutual acceptance; friendship must exist ≥ 24 h before sale opening | profile (limit, acceptance), reservation (24 h) |
| R5 | Friend request by email; invitation sent if person has no account; pending invitations expire after 7 days | profile |
| R6 | Buyer pays; each ticket issued in the beneficiary's name; no transfer or resale | reservation, profile |
| R7 | Hold covers 1–6 contiguous seats in one row, each for a different beneficiary; server re-checks friendship; all or nothing | reservation |
| R8 | Virtual queue: opens before sale (default 15 min); max 3× capacity; admission pass per user/event; max 3 failed attempts before re-queuing | queue |
| R9 | Holding seats keeps them for 10 min; expiry can be extended by at most 120 s during payment | reservation |
| R10 | A hold that ends due to the user (expired, declined, cancelled) counts as one failed attempt; platform failures do not count | reservation, queue |
| R11 | Sale confirmed only with successful payment; simulator approves 80%, declines 20% (IMP-54) | reservation, payment |
| R12 | Only the holder can cancel a ticket, up to 48 h before the event; seat returns to inventory, full refund. Once every ticket of a purchase is cancelled, its buyer can queue and buy again in the event (IMP-57) | reservation, payment, queue |
| R13 | One event per venue per day; manager can only manage own events (others → 404) | catalog, reservation |
| R14 | Prices only changeable while PAUSED or DRAFT; pausing only until 48 h before event | catalog, reservation |
| R15 | Manager can cancel own event: queue closes, holds released, all sold tickets fully refunded | catalog, reservation, payment |
| R16 | No ticket is sold once the event has started: the sale closes by itself at `starts_at`, a hold never outlives it, and a started event cannot be created, published or resumed. A payment already under way finishes | reservation (decides), catalog (closes the sale) |
| R17 | Only user accounts buy tickets and have friends; artists and managers only offer and administer events (403) | queue, reservation, profile |
| R18 | At most 5 friend requests in 24 h, and one per recipient; the answer never tells whether the account exists or rejected it | profile |
| R19 | When the last ticket is paid, the queue empties: whoever waits or is choosing seats is told that the sale ended. While a seat is only held the queue goes on, because its payment may fail. If a ticket is cancelled later, the queue opens again | reservation (decides), queue |

**Event sale states:** `DRAFT → ON_SALE ⇄ PAUSED → CANCELLED`; `CLOSED` set automatically when the event starts (R16); sold out is not a sale state: reservation announces it with `event.sold_out` (R19).

### 1.4 Delivered Scope

**MVP (delivered):**
- Catalogue filtered by city, venue and event, with availability and seat map
- Registration, password recovery and login (auth); profile view/edit and friends list (profile)
- Virtual queue with rate-limited admission
- Seat selection and hold (10 min, all or nothing) with beneficiary assignment
- Simulated payment with idempotency and uncertain-outcome handling
- Ticket issuing, viewing and cancellation by the holder
- Manager web interface: own events only; pause/resume, prices while paused, cancel with 100% refund, sales totals
- Health checks, metrics, structured logs and correlation identifiers

**Out of scope:** venue rental, refund policy, real payments, ticket transfer or resale.

**User journeys summary:**

| ID | Journey | Key acceptance criteria |
|----|---------|------------------------|
| UJ1 | Browse availability (Visitor) | No account needed; at most 5 s old; works while reservation/payment are down |
| UJ2 | Register, recover, log in (Visitor) | Duplicate email → 409; unverified → Visitor only; login returns 15-min JWT |
| UJ3 | Add a friend (User) | Mutual acceptance; 51st friend → 409; friendship < 24 h before sale → refused |
| UJ4 | Queue and admission (User) | Single entry per event; position retained on refresh/other device; when the last ticket is sold everyone in the queue is told and leaves it (R19) |
| UJ5 | Hold and pay: main flow (User) | 1–6 contiguous seats; linked friends only; seats held 10 min; issued only after SUCCEEDED |
| UJ6 | Uncertain payment (User) | PAYMENT_UNCERTAIN shown, never success before PAID; resolved within 120 s |
| UJ7 | Last seats contention (User) | Only one winner; others get 409 with nothing held |
| UJ8 | Hold expiry (User) | Seats free within 15 s; after 3 failed attempts → back of queue |
| UJ9 | Cancel a ticket (User, holder) | Up to 48 h before event; seat returns to inventory; payer gets refund |
| UJ10 | Administer an event (Manager) | Own events only; cannot close a sale; non-owner → 403/404 |
| UJ11 | Cancel an event (Manager) | Queue closes, holds released, all tickets cancelled and refunded |

### 1.5 Volume, Load and Resource Assumptions

**Demonstration dataset (seed script):**

| Item | Real-world | Demonstration |
|------|-----------|---------------|
| Cities / venues / events | 3 / 9 / several per month | 3 / 12 / 18 on start (6 of the demo manager and 12 of artists), more from the manager console |
| Seats | 26,000 per city per round | Up to 20,000 per event |
| Registered users | 100,000+ | 14 demo accounts, 500 generated ones, and 5,000 users of the load tests with JWTs signed on the fly |

**Peak workload:**

| Aspect | Real-world | Demonstration |
|--------|-----------|---------------|
| Users at sale opening (class A) | 100,000 (5× capacity) | 5,000 virtual users (Locust) |
| Peak availability queries | ~20,000 req/s | 1,000 req/s |
| Peak queue polling | ~12,000 req/s | ~1,000 req/s |
| Peak reservation attempts | limited by admission rate | 80 attempts/s offered; ≤ 50 admitted/s |
| Peak payments | sell out in minutes | 25 payment attempts/s |

**Minimum host requirements:**

| Resource | Minimum (functional) | Recommended (with load) |
|----------|---------------------|------------------------|
| OS | 64-bit Linux (Ubuntu 22.04+) | Same |
| Software | Docker Engine 24+, Compose v2, git | + Python 3 and Locust |
| CPU | 4 vCPU | 8 vCPU |
| Memory | 8 GB RAM | 16 GB RAM |
| Disk | 40 GB | 100 GB SSD |
| Network | Port 443 free | Second machine for load generator |

### 1.6 Measurable Targets

| ID | Indicator | Demo target | Experiment |
|----|-----------|------------|------------|
| M1 | p95 latency availability query | ≤ 250 ms at 1,000 req/s | E2 |
| M2 | p95 latency POST /v1/holds | ≤ 600 ms at 50 holds/s | E2 |
| M3 | p95 latency checkout | ≤ 3 s at 25 payments/s | E2 |
| M4 | 5xx rate on availability during peak | < 0.5% | E2 |
| M5 | Overbooking | 0 | E1 |
| M6 | Duplicate hold or charge on retry | 0 | E1, E3 |
| M7 | Availability age (p99) | ≤ 5 s | E7 |
| M8 | Time to free seats after expiry | ≤ 15 s | E6 |
| M9 | Recovery after container crash | ≤ 30 s until ready | E3 |
| M10 | Availability queries while purchase path is down | ≥ 99% | E3 |
| M11 | Unauthorised attempts rejected | 100% | E4 |
| M12 | Uncertain payment resolved | ≤ 120 s, never success before PAID | E3 |
| M13 | 5xx errors during update or rollback | 0 | E5 |
| M14 | p95 latency join queue / check status | ≤ 200 ms at 1,000 polls/s | E2 |
| M15 | Admission control violations | 0; "queue full" at p95 ≤ 200 ms | E1, E2 |
| M16 | 5xx rate on holds/checkout during peak | < 1% | E2 |
| M17 | Sell-out: seats sold = capacity | 100% of capacity | E1 |
| M20 | p95 latency login (Argon2id) | ≤ 500 ms at 20 logins/s | E2 |

### 1.7 Mandatory Constraints and Design Responses

| Constraint | Design response |
|-----------|----------------|
| Concentrated influx at opening; queries >> confirmations | Virtual queue (ADR-03) + Redis availability cache ≤ 5 s old (ADR-04) |
| Multiple users request last seat simultaneously; lost responses cause retries | Atomic `UPDATE WHERE status='FREE'` (ADR-01); `Idempotency-Key` on POST /v1/holds and checkout (ADR-08) |
| Component becomes slow or unavailable during reservation | Circuit breaker reservation→payment; PAYMENT_UNCERTAIN + reconciliation (S2); 503 on event stack down while browsing continues (M10) |

---

## 2. Architecture Views

6 independently deployable business services: **catalog, auth, profile, queue, reservation, payment**. Each owns its data store. RabbitMQ carries async events. `psp-sim` simulates the payment gateway.

### 2.1 System Context

TicketGuard is reached through a single HTTPS domain. The payment gateway is the only external system; email is written to a log. The operator has local access only.

| Entity | Type | Interaction | Trust boundary |
|--------|------|-------------|---------------|
| Visitor | Person | Browses catalogue over HTTPS | Untrusted |
| User | Person | Queue, reservation, payment, friends, tickets | Untrusted, authenticated |
| Manager | Person | Own events: pause, prices, cancellation, totals | Untrusted, authenticated + authorised |
| Operator | Person | Reads metrics and logs (local only) | Trusted, local |

### 2.2 Service Decomposition

Public traffic enters only through **Traefik** (TLS, per-IP rate limiting, balancing; the static files come from nginx) → **API gateway** (per-account rate limiting, routing by path and event id). Neither has business logic. Each service reads user and role from the JWT.

| Service | Responsibility | Owned store | Consumes | Publishes |
|---------|---------------|-------------|----------|-----------|
| catalog-service | Cities, venues, events, prices, availability read view | catalog_db; redis-cache | events: availability.changed, availability.snapshot | event.published, event.status_changed, event.prices_changed |
| auth-service | Accounts, credentials, token issuing | auth_db | — | user.registered, user.identity_changed |
| profile-service | Personal data, friends | profile_db | user.registered | friendship.created, friendship.removed |
| queue-service | Virtual queue and admission pass | redis-queue (AOF) | event.published, event.status_changed, hold.created, hold.closed, friendship.*, ticket.issued, ticket.cancelled, event.sold_out | admission.granted, admission.ended |
| reservation-service | Per-seat inventory, holds, orders, tickets, cancellation | reservation_db | payment (sync); event.published, event.status_changed, event.prices_changed, admission.*, payment.completed, friendship.*, user.identity_changed | availability.changed, availability.snapshot, hold.created, hold.closed, ticket.issued, ticket.cancelled, event.sold_out |
| payment-service | Simulated charges and refunds, idempotency | payment_db | psp-sim (sync); ticket.cancelled | payment.completed |

**Boundary justification:**

| Service | Why separate | Scales/fails independently |
|---------|-------------|---------------------------|
| catalog | Read-heavy (30:1+ at peak) over rarely-changing data | Scales to 4 instances; if down, purchases continue |
| auth | Credentials most sensitive; Argon2id is CPU-heavy; login peak | Scales apart from profile; purchases never call auth |
| profile | Personal data/friendships change often, low load | Not on purchase path; reservation keeps local copy |
| queue | Different data model (Redis sorted set) + different load | Absorbs opening surge; if Redis lost, users re-enter |
| reservation | Owns the allocation invariant; one event = one database | Runs in event stack; each event has own DB |
| payment | External integration with its own failure modes | Failure contained by circuit breaker |

**Data ownership:**

| Data item | Owner | Copy elsewhere | Store |
|-----------|-------|---------------|-------|
| Account, credentials, token key | auth | Token claims (read locally) | auth_db |
| Personal data (name, phone, city) | profile | Email from user.registered | profile_db |
| Friendship and pending invitations | profile | friend_links in reservation (via events) | profile_db; reservation_db |
| Cities, venues, events, zones, prices, sale status | catalog | Layout and owner in reservation (from event.published) | catalog_db |
| Availability per zone and seat map | reservation | Disposable copy in catalog (≤ 5 s) | reservation_db; redis-cache |
| Queue entry and admission pass | queue | None | redis-queue (AOF) |
| Seats, holds, claims, attempts, orders, tickets | reservation | Tickets by user in common DB (real context) | reservation_db |
| Payments and refunds | payment | Order status in reservation (from payment.completed) | payment_db |

### 2.3 Business Consistency

**Confirmation transaction** (reservation-service): on successful payment → seats HELD→SOLD, tickets issued, reservation CONFIRMED — single transaction.

**Invariants:**

| ID | Invariant | Mechanism |
|----|-----------|-----------|
| I1 | Seat has one state (FREE/HELD/SOLD); if SOLD, exactly one active ticket | PK (event_id, seat_id); atomic `UPDATE WHERE status='FREE'`; partial unique index |
| I2 | Each person: at most 1 seat per event (held or sold) | claims table PK (event_id, user_id) |
| I3 | Each buyer: at most 1 active/paying/confirmed reservation per event; a confirmed one stops counting when all its tickets are cancelled (IMP-57) | Partial unique index (event_id, buyer_id), with `active_buyer` |
| I4 | One payment confirms only once | Idempotency key order_id + processed_messages table |
| I5 | A reservation leaves ACTIVE or PAYING exactly once | Conditional UPDATE on reservation status |

**State machines:**

| Entity | Transitions |
|--------|------------|
| Seat | FREE → HELD → SOLD; HELD → FREE (expiry/cancellation); SOLD → FREE (ticket cancellation) |
| Reservation | ACTIVE → PAYING → CONFIRMED; ACTIVE → EXPIRED; ACTIVE → CANCELLED; PAYING → PAYMENT_DECLINED / EXPIRED / CANCELLED |
| Order | PENDING_PAYMENT → PAID; PENDING_PAYMENT → PAYMENT_FAILED / EXPIRED_UNPAID; PENDING_PAYMENT → PAYMENT_UNCERTAIN → PAID / PAYMENT_FAILED / EXPIRED_UNPAID |
| Payment | PENDING → SUCCEEDED / FAILED; SUCCEEDED → REFUNDED |
| Ticket | ISSUED → CANCELLED |
| Event sale status | DRAFT → ON_SALE ⇄ PAUSED; DRAFT/ON_SALE/PAUSED → CANCELLED; ON_SALE/PAUSED → CLOSED (automatic at `starts_at`; catalog looks every 30 s) |
| Queue entry | WAITING → ADMITTED; WAITING → LEFT (also when sold out); ADMITTED → EXPIRED / DONE (also when sold out) |

### 2.4 Deployment

One Linux host, Docker Engine + Compose v2. Two Compose projects: **platform** and **event** stacks.

Networks: `edge` (traefik, api-gateway, web-client), `app` (platform services), private data network per service (TB3), `event` (inside event stack), `link` (TB5, shared by both stacks — only api-gateway, event-gateway, reservation, payment, auth, rabbitmq, prometheus).

Entry point: only Traefik publishes port 443 (80 redirects to it). Grafana on 127.0.0.1 only.

**Container inventory:**

| Container (stack) | Instances | Networks | Memory limit | Notes |
|-------------------|-----------|----------|-------------|-------|
| traefik (platform) | 1 | edge | 512 MB | TLS, per-IP rate limiting |
| api-gateway (platform) | 2 | edge, app, link | 512 MB each | Per-account limits, routing by path + X-Event-ID |
| web-client (platform) | 1 | edge | 64 MB | Static files (nginx) |
| catalog-service (platform) | 2 / 1,2,4 | app, catalog data | 256 MB each | Stateless; scaled with --scale |
| queue-service (platform) | 2 | app, queue data | 256 MB each | State in redis-queue; one admission worker at a time (lock) |
| auth-service (platform) | 1 | app, auth data, link | 384 MB | Argon2id needs memory per login; reservation reads its public keys over `link` |
| profile-service (platform) | 1 | app, profile data | 256 MB | — |
| payment-service (platform) | 3 / 1,3 | app, payment data, link | 256 MB each | No public route; stateless, so that one overloaded instance does not open the circuit breaker (IMP-55) |
| psp-sim (platform) | 1 | app | 128 MB | External payment gateway simulator |
| catalog_db, auth_db, profile_db, payment_db | 1 each | own data network | 256 MB each | PostgreSQL 16 |
| redis-cache (platform) | 1 | catalog data | 128 MB | Availability cache (disposable) |
| redis-queue (platform) | 1 | queue data | 256 MB | Virtual queue (AOF) |
| rabbitmq (platform) | 1 | app, link | 512 MB | Durable queues, publisher confirms |
| prometheus, grafana, loki, log collector | 1 each | app, link | 512/256/512/128 MB | Grafana on 127.0.0.1 |
| event gateway (event) | 1 | event, link | 512 MB | Traefik; balances reservation instances |
| reservation-service (event) | 2 / 1,2 | event, link | 384 MB each | Stateless; consistency in DB |
| reservation-worker (event) | 1 | event, link | 256 MB | Same image, `ROLE=worker`: consumer, outbox relay, expiry, reconciler, availability |
| reservation_db (event) | 1 | event | 1 GB | PostgreSQL 16; event's own DB |

Memory limits: 10.1 GiB total (caps, 35 containers); 1.8 GiB in use at rest.

#### Navigation flow and instances

What each click of a person uses, and how many instances answer. Blue runs once for the whole platform; orange is the event stack, which sells the seats.

![Navigation flow of TicketGuard, with the services and instances behind each step](platform-flow.svg)

| Scope | What | Instances |
|---|---|---|
| Whole platform | api-gateway, catalog-service, queue-service | 2 each |
| Whole platform | payment-service | 3 |
| Whole platform | traefik, web-client, auth-service, profile-service, psp-sim, RabbitMQ, each database and each Redis | 1 each |
| Event stack | reservation-service | 2 |
| Event stack | event-gateway, reservation-worker, reservation_db | 1 each |

**Per concert.** The design gives each concert its own event stack (ADR-12). That is planned, not built: today one event stack serves all the concerts.
What each concert does have of its own is data: its line in redis-queue, with its own rate and limit, and its seats, holds, orders and tickets in reservation_db.

When the number of replicas changes in `deploy/*/compose.yaml`, this drawing and the table above have to change too.

**Trust boundaries:**

| ID | Boundary | Control |
|----|----------|---------|
| TB1 | Internet → Traefik | TLS, rate limiting per IP, max request size |
| TB2 | Traefik → API gateway → services | Per-account limits; each service reads user/role from token |
| TB3 | Service → its own store | Private data network + per-service credentials |
| TB4 | payment-service → psp-sim | Explicit contract, adapter with timeout |
| TB5 | platform stack ↔ event stack | link network (limited containers); user token + service token re-read |

### 2.5 Interaction Sequences

#### S1. Successful flow: browsing to tickets

| Step | From → To | Call | Resulting state | Timeout |
|------|----------|------|----------------|---------|
| 1 | Visitor → catalog | GET /v1/events, GET /v1/events/{id}/availability | Read from cache | 2s |
| 2 | User → auth | POST /v1/auth/login | Access token (15 min) | 2s |
| 3 | User → queue | POST /v1/queues/{eventId}/entries | Entry WAITING | 2s |
| 4 | User → queue | GET /v1/queues/{eventId}/entries/{id} (polled) | ADMITTED + admission pass | 2s |
| 5 | User → reservation | POST /v1/holds (X-Event-ID, Idempotency-Key, X-Admission-Pass, seat_ids, beneficiaries) | All seats HELD or none; reservation ACTIVE, expires_at = now + 10 min | 3s |
| 6 | reservation (local) | Check beneficiaries against friend_links | Valid → claims inserted; else 422 | — |
| 7 | User → reservation | POST /v1/holds/{id}/checkout | Reservation PAYING; order PENDING_PAYMENT | 5s |
| 8 | reservation → payment | POST /internal/v1/payments | Payment PENDING → SUCCEEDED | 1.2s/attempt |
| 9 | payment → rabbitmq | Event payment.completed (outbox) | — | — |
| 10 | reservation | Confirmation transaction | Seats SOLD; tickets issued; reservation CONFIRMED; order PAID | — |
| 11 | reservation → rabbitmq | availability.changed + hold.closed | Catalogue cache updated; queue frees slot | — |
| 12 | User → reservation | GET /v1/orders/{id}, GET /v1/tickets | Order PAID; tickets visible | 3s |

#### S2. Degraded: slow or unavailable payment (uncertain outcome)

| Step | What happens | State | Client sees |
|------|-------------|-------|------------|
| 1 | User checks out; reservation moves to PAYING | Reservation PAYING | — |
| 2 | payment doesn't answer within 1.2 s; reservation retries up to 2× (200 ms, 400 ms) with same Idempotency-Key | No change | Waiting |
| 3 | Retries exhausted; circuit breaker counts failure | Order PAYMENT_UNCERTAIN; seats stay HELD | 202 Accepted with `status: PAYMENT_UNCERTAIN, retry_after: 5` |
| 4 | Client polls GET /v1/orders/{id} every 5 s | No change | Current state; never "success" before PAID |
| 5 | Reconciler (every 10 s) queries GET /internal/v1/payments?idempotency_key=... | — | — |
| 6a | Payment turns out SUCCEEDED | Confirmation runs; order PAID | Tickets available |
| 6b | Payment turns out FAILED | Order PAYMENT_FAILED; seats released; one failed attempt | Failed-payment message |
| 6c | 120 s elapsed with no answer | Order EXPIRED_UNPAID; seats released | Expiry notice |
| 7 | Successful payment arrives for EXPIRED_UNPAID order | Payment SUCCEEDED → REFUNDED | Simulated refund |

#### S3. Last seat — simultaneous requests and lost response

| Step | What happens | State | Client sees |
|------|-------------|-------|------------|
| 1 | N users send POST /v1/holds for the last seat | Seat FREE | — |
| 2 | Each runs atomic UPDATE WHERE status='FREE' | One holds; rest get 0 rows | One 201; others 409 `seats_unavailable` |
| 3 | Winner's 201 response lost on network | Reservation ACTIVE | Client doesn't know result |
| 4 | Client retries with same Idempotency-Key | No change | 201 with same reservation + `Idempotent-Replayed: true` |
| 5 | Client retries with another key | No change | 200 with existing reservation |
| 6 | Client never recovers | — | GET /v1/holds?status=active&event_id=... returns reservation |

#### S4. Degraded: event stack down while users browse

| Step | What happens | Client sees |
|------|-------------|------------|
| 1 | Event stack (reservation) stopped; or payment; or queue | — |
| 2 | catalog has no dependency on reservation/payment/auth/profile | Browsing keeps service level (M10) |
| 3 | availability_as_of > 30 s → stale: true | Availability shown as "approximate" |
| 4 | Event gateway: no healthy backend → 503 with Retry-After: 10 | Clear message + retry |
| 5 | Docker restarts; reservation publishes full availability snapshot | Availability up to date within 30 s |
| 6 | Expired holds released by expiry sweeper within 15 s | Seats return to inventory |
| 7 | queue down: nobody can join queue; browsing continues | Clear message, retry later (accepted limit v1) |

#### S5. Declined payment and three attempts

| Step | What happens | State | Client sees |
|------|-------------|-------|------------|
| 1–3 | User holds → pays → psp-sim declines | PAYMENT_FAILED; seats FREE; attempts 1 | `payment_declined`, 2 attempts left |
| 4 | User chooses seats again (attempts 2 and 3 repeat) | New holds | Seat map again |
| 5 | Third failed attempt → hold.closed published | Attempts 3; pass ended | `payment_declined`, no attempts left |
| 6 | User joins queue again | WAITING at back | New position |

#### S6. Cancellation of an event (100% refund)

| Step | What happens | State | Client sees |
|------|-------------|-------|------------|
| 1 | Manager cancels own event (other manager → 404, user → 403) | Event CANCELLED; event.status_changed published | Event shown as cancelled |
| 2 | queue closes and ends every pass | Queue closed | Queue users told event is cancelled |
| 3 | reservation cancels holds and all sold tickets | Holds CANCELLED; tickets CANCELLED; hold.closed + ticket.cancelled published | — |
| 4 | payment refunds each payer in full (idempotent per ticket) | Payment SUCCEEDED → REFUNDED | Ticket shown as cancelled and refunded |
| 5 | reservation publishes availability.changed | Catalogue cache updated | Availability no longer offered |

---

## 3. API and Message Contracts

All public and internal APIs are HTTP/JSON, specified in OpenAPI 3.1 (`contracts/openapi/ticketguard-v1.yaml`).

### 3.1 Common Conventions

| Topic | Convention |
|-------|-----------|
| Versioning | `/v1` path prefix; compatible changes additive; incompatible → `/v2` coexisting with `/v1` |
| Format | UTF-8 JSON; ISO 8601 dates UTC; UUID v4 identifiers; amounts as integers in minor unit (MXN) |
| Authentication | `Authorization: Bearer <JWT>` with user id, role and expiry, signed with RS256. Every service verifies the signature with the public keys of auth-service (JWKS), kept in memory |
| Correlation | `X-Request-ID` (generated by API gateway if missing) propagated in every call and event as `correlation_id` |
| Routing by event | Purchase calls carry `X-Event-ID` header for routing to event stack |
| Admission | POST /v1/holds carries `X-Admission-Pass` |
| Idempotency | `Idempotency-Key` header (UUID) required on POST /v1/holds, POST /v1/holds/{id}/checkout, POST /internal/v1/payments. Kept 24 h |
| Pagination | Cursor-based: `?limit=20&cursor=...` (max 100); response has `items` and `next_cursor` |
| Errors | RFC 9457 (`application/problem+json`) with `type`, `title`, `status`, `code`, `detail`, `request_id`, `retry_after` |
| Limits | 429 `too_many_requests`; 503 `service_unavailable`; 503 `queue_full` |

### 3.2 APIs per Service

**catalog-service:**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| GET /v1/cities | Public | Cities |
| GET /v1/events | Public | Paginated list with filters |
| GET /v1/events/{eventId} | Public | Detail with venue, zones, prices, sale status |
| GET /v1/events/{eventId}/availability | Public | Availability per zone: available, as_of, stale |
| GET /v1/events/{eventId}/zones/{zoneId}/seatmap | Public | Free/not-free seats by row (cached, indicative) |
| POST /v1/manager/events | manager | Creates event; creator becomes owner |
| GET /v1/manager/events | manager | Own events only (paginated) |
| PATCH /v1/manager/events/{eventId}/prices | manager (owner) | Changes zone prices (DRAFT or PAUSED only) |
| POST /v1/manager/events/{eventId}/pause | manager (owner) | Pauses sale (not within 48 h of event) |
| POST /v1/manager/events/{eventId}/resume | manager (owner) | Resumes sale |
| POST /v1/manager/events/{eventId}/cancel | manager (owner) | Cancels event with 100% refund (202 async) |

**auth-service:**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| POST /v1/auth/register | Public | Creates account (Argon2id); publishes user.registered |
| POST /v1/auth/password-reset | Public | Requests reset link (always 202, link written to log) |
| POST /v1/auth/password-reset/confirm | Reset token | Sets new password |
| POST /v1/auth/login | Public | Returns access_token (15 min) + refresh_token (7 days) |
| POST /v1/auth/refresh | Refresh token | Rotates the refresh token |
| GET /.well-known/jwks.json | Public | Public keys for JWT validation (real context) |
| POST /v1/auth/password | user | Changes own password (current password required) |

**profile-service:**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| GET /v1/profile/me | user | Own profile |
| PATCH /v1/profile/me | user | Changes name, phone or city |
| GET /v1/friends | user | Own friends with friendship date (paginated) |
| GET /v1/friends/requests | user | Pending requests received |
| POST /v1/friends/requests | user | Requests friendship by email (202 whatever the recipient; 429 after 5 in 24 h, R18) |
| POST /v1/friends/requests/{id}:accept | Receiving user | Accepts; publishes friendship.created |
| POST /v1/friends/requests/{id}:reject | Receiving user | Rejects; the sender is not told |
| DELETE /v1/friends/{userId} | user | Removes friendship; publishes friendship.removed |

**queue-service:**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| POST /v1/queues/{eventId}/entries | user | Joins queue; 200 if already in |
| GET /v1/queues/{eventId}/entries/{entryId} | Entry owner | State + position + poll_after; ADMITTED includes admission_pass |
| DELETE /v1/queues/{eventId}/entries/{entryId} | Owner | Leaves queue |

**reservation-service:**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| POST /v1/holds | user + admission pass | Holds 1–6 chosen contiguous seats for 10 min; all or nothing |
| GET /v1/holds/{holdId} | Owner | State, expires_at, seats, beneficiaries, total, attempts_left |
| GET /v1/holds?event_id=&status=active | Owner | Own reservations (recovery after timeout) |
| DELETE /v1/holds/{holdId} | Owner | Cancels reservation; counts as failed attempt |
| POST /v1/holds/{holdId}/checkout | Owner | Starts payment; 200 PAID / 202 PAYMENT_UNCERTAIN / 402 declined |
| GET /v1/orders/{orderId} | Buyer | Order state |
| GET /v1/tickets?role=holder\|buyer | user | Own tickets (paginated) |
| GET /v1/tickets/{ticketId} | Holder or payer | Detail |
| POST /v1/tickets/{ticketId}/cancel | Holder only | Cancels up to 48 h before event; triggers refund |
| GET /v1/manager/events/{eventId}/sales | manager (owner) | Totals per zone: free/held/sold |

**payment-service (internal only):**

| Operation | Permission | Description |
|-----------|-----------|-------------|
| POST /internal/v1/payments | Service (payments:write) | Creates charge; 201 new / 200 idempotent |
| GET /internal/v1/payments/{paymentId} | Service | Payment state |
| GET /internal/v1/payments?idempotency_key= | Service | Resolves uncertain results |
| POST /internal/v1/payments/{paymentId}/refunds | Service | Idempotent refund |
| POST /psp/charges (psp-sim) | Internal network | Simulated charge: 80% approved, 20% declined, 100–500 ms delay |

### 3.3 Executable Examples

**Hold two contiguous seats:**
```http
POST /v1/holds HTTP/1.1
Authorization: Bearer <access_token>
X-Event-ID: b3a1f0d2-7c44-4e0a-9a6e-1d2c3b4a5f60
X-Admission-Pass: <pass>
Idempotency-Key: 6f1c2b7e-9d3a-4c55-a1b0-0e2f7b8c9d10
Content-Type: application/json

{"event_id": "b3a1f0d2...", "seats": [
  {"seat_id": "B1-R05-S12", "beneficiary_id": "<buyer id>"},
  {"seat_id": "B1-R05-S13", "beneficiary_id": "11111111-2222-4333-8444-555555555555"}
]}
```

Response 201:
```json
{"id": "0c9d1e52...", "status": "ACTIVE", "expires_at": "2026-12-05T20:10:00Z",
 "attempts_left": 3, "total": {"amount_minor": 240000, "currency": "MXN"}}
```

Seats unavailable (409):
```json
{"type": "https://ticketguard.example/errors/seats_unavailable", "status": 409,
 "code": "seats_unavailable", "detail": "Seat B1-R05-S13 is no longer free."}
```

**Checkout responses:**
```http
POST /v1/holds/0c9d1e52.../checkout HTTP/1.1
X-Event-ID: b3a1f0d2...
Idempotency-Key: 9b8a7c6d...

{"payment_method": {"type": "simulated_card", "token": "tok_ok"}}
```

202 uncertain:
```json
{"order_id": "4d5e6f70...", "status": "PAYMENT_UNCERTAIN", "retry_after": 5}
```

402 declined:
```json
{"code": "payment_declined", "status": 402, "attempts_left": 2}
```

### 3.4 Messaging

Exchange: `ticketguard.events` (topic, durable). Common envelope: `event_id`, `type`, `schema_version`, `occurred_at`, `producer`, `correlation_id`, `data`.

| Routing key | Producer | Consumers | Key data | Notes |
|-------------|---------|-----------|----------|-------|
| event.published | catalog | reservation, queue | event_id, owner_id, venue_id, zones (rows, seats, price), sale_opens_at, starts_at | reservation creates seats idempotently |
| event.status_changed | catalog | queue, reservation | event_id, status, sale_opens_at | CANCELLED → close queue, cancel holds |
| availability.changed | reservation | catalog | event_id, zone_id, available, held, sold, version, as_of | Coalesced per zone every 1 s |
| availability.snapshot | reservation | catalog | All zones of an event | At startup and on request |
| admission.granted | queue | reservation | event_id, user_id, pass_id, inactive_expires_at | reservation checks pass locally |
| admission.ended | queue | reservation | event_id, user_id, pass_id, reason | reservation stops accepting that pass |
| hold.created | reservation | queue | hold_id, event_id, user_id, pass_id, expires_at | Pass in use: stops the inactivity timer |
| event.prices_changed | catalog | reservation | event_id, zones (price) | New holds use the new price; sold seats keep the price paid |
| hold.closed | reservation | queue | hold_id, event_id, user_id, reason, counts_as_attempt, attempts | queue frees slot; PAID/3rd attempt → entry DONE |
| payment.completed | payment | reservation | payment_id, order_id, status, failure_code | Triggers confirmation or failure |
| ticket.issued | reservation | queue; common tickets view (planned) | ticket_id, event_id, holder_id, payer_id, seat_id | Feeds per-user tickets table |
| ticket.cancelled | reservation | payment, queue; common tickets view (planned) | ticket_id, order_id, reason, refund_amount_minor | payment refunds idempotently; queue lets the buyer in again when no ticket is left |
| friendship.created/removed | profile | reservation, queue | user_id, friend_id, since | reservation keeps friend_links |
| user.registered | auth | profile | user_id, email, role, registered_at | profile creates empty profile idempotently |
| user.identity_changed | auth | reservation | user_id, identity_verified | Simulated check (IMP-59): who is offered in the list of friends |

**Guarantees:**
- **Delivery:** at-least-once. Transactional outbox in same transaction as state change; relay publishes every 200 ms.
- **Duplicates:** each consumer records `event_id` in `processed_messages` and discards repeats.
- **Acks and retries:** manual ack after transaction commits; 3 retries (1 s, 5 s, 30 s via TTL delay queues), then `<queue>.dlq`.
- **Ordering:** no global ordering; consumer resolves via version (availability) and state machine validation.

### 3.5 Permission Matrix

| Resource | Visitor | User | Artist / Manager | Service |
|---------|---------|------|---------|---------|
| Catalogue and availability | Read | Read | Read | — |
| Virtual queue | — | Own only | — | — |
| Hold and order | — | Own only (404 otherwise) | — | — |
| Ticket | — | View if holder/payer; cancel only if holder | — | — |
| Account and password | — | Own only | Own only | — |
| Profile | — | Own only | Own only | — |
| Friends | — | Own only | — (403) | — |
| Create events | — | — | Yes (becomes owner) | — |
| Pause/resume/prices/cancel/totals | — | — | Owner only (404 for another manager; 403 for user) | — |
| Payments and refunds | — | — | — | Service token only |

> Foreign resources answer **404**, not 403 (prevents resource enumeration). 403 reserved for role violations.

---

## 4. Technical Mechanisms and Tools

### 4.1 Technology Stack

| Layer | Tool | Version | Rationale |
|-------|------|---------|-----------|
| Services | Python + FastAPI + Uvicorn | Python 3.12 | Fast API development with generated OpenAPI |
| Data access / migrations | SQLAlchemy + Alembic | SQLAlchemy 2.x | Versioned migrations per service |
| Databases | PostgreSQL | 16 | Transactions, partial unique indexes, atomic UPDATE |
| Cache and queue | Redis | 7.x | Availability cache; sorted set for queue |
| Broker | RabbitMQ | 3.13 | Durable queues, publisher confirms, TTL retries, DLQ |
| Edge proxy | Traefik | v3.x | TLS, per-IP rate limiting; no business logic |
| API gateway | Traefik (2 instances) | v3.x | Per-account rate limiting, routing by path + X-Event-ID |
| Event gateway | Traefik (event stack) | v3.x | Balances reservation instances |
| Web interfaces | HTML/JS + nginx | nginx 1.28 | Minimal static client |
| Orchestration | Docker Engine + Compose v2 | 24+ | One host, two stacks, --scale |
| Observability | Prometheus + Grafana + Loki + Promtail | 2.x/11.x/3.x | Metrics, logs, dashboards |
| Load testing | Locust (Python) | 2.x | Python scenarios; p95, error rate, throughput |
| CI | GitHub Actions | — | Lint, tests, images, contract verification |

### 4.2 Routing, Discovery and Replication

| Mechanism | Status | Configuration | Verification |
|-----------|--------|--------------|-------------|
| Routing + load balancing | Implemented (Traefik) | Prefix rules: /v1/events→catalog, /v1/queues→queue, /v1/auth→auth, /v1/profile→profile; purchase paths by path + X-Event-ID | E2: distribution read from API gateway metrics |
| Discovery + instance add/remove | Implemented | Traefik Docker provider + labels; API gateway resolves via Compose DNS with active health checks | Stop/start instance, watch join/leave |
| Stateless service replication | Implemented (api-gateway×2, catalog×2, queue×2, payment×3, reservation×2) | State in PostgreSQL/Redis/RabbitMQ, not in process (except the per-account limits, counted in each api-gateway). In queue, one instance at a time admits people (lock in Redis, 3 s) | Same request from any instance → same result |
| Autoscaling + event stack deployment | Planned (real context only) | Deployment script adds route; reactive margin | — |
| Database replication | Not applicable | Documented limitation; single instance per event DB | — |

### 4.3 Health and Recovery

| Mechanism | Status | Configuration | Verification |
|-----------|--------|-------------|-------------|
| Process liveness | Implemented | GET /health/live: 200 if process serves | docker kill + measure restart time |
| Readiness | Implemented | GET /health/ready: 200 only with DB and migrations OK | Stop pg-reservation → instances leave balancer |
| Traffic removal | Implemented | Compose healthcheck (5s interval, 2s timeout, 3 retries, 20s start) + active health check on /health/ready | E3: 0 requests to non-ready instance |
| Automatic restart | Implemented | restart: unless-stopped | Target M9: ready in ≤ 30 s |
| Loss of whole host | Not tolerated | Total outage. `deploy/backup.sh` (pg_dump of the five databases) and `deploy/restore.sh`; run by hand, not scheduled | Restore on an empty copy: 72 s, then a purchase; over a running one: 50 s |

### 4.4 Timeouts, Retries, Circuit Breaker and Saturation

| Hop | Timeout | Retries | Behaviour |
|-----|---------|---------|-----------|
| Client → Traefik → API gateway → service | 5 s | None server-side | 504 if exceeded |
| catalog → redis-cache | 100 ms | None | On failure: reads from catalog_db |
| reservation → payment | 1.2 s/attempt | Up to 2 (200 ms + 400 ms), same Idempotency-Key | PAYMENT_UNCERTAIN |
| payment → psp-sim | 1.0 s | None | FAILED with failure_code=psp_timeout |
| SQL queries on hot path | statement_timeout 2 s; lock_timeout 500 ms | None | 503 with Retry-After |

**Circuit breaker** (reservation→payment): opens after 5 failures in 10 s; stays open 30 s; probes with one call. While open → 503 `payment_unavailable` instantly.

**Saturation:** per-IP rate limiting (Traefik), per-account limits (API gateway), bounded connection pools (20/instance), 429/503 with Retry-After. Queue capped at 3× capacity.

### 4.5 Authentication, Authorisation, Secrets and Encryption

| Measure | Status | Detail |
|---------|--------|--------|
| User authentication | Implemented | Argon2id; 15-min JWT; 7-day refresh token with rotation |
| Token verification | Implemented | RS256 signature, issuer and expiry verified by every service with the JWKS of auth-service, cached: sales go on if auth-service is down |
| Authorisation | Implemented | Each service reads user/role from token; checks role and resource ownership; foreign resources → 404 |
| Service tokens | Implemented | JWT with aud + scope per service for /internal routes |
| Admission pass | Implemented | Opaque value per (user, event); reservation checks against admissions table |
| Network between stacks | Implemented | link network attached only to TB5 containers |
| Secrets | Implemented | Docker secrets or env vars from .env (not in version control); per-service DB credentials |
| Encryption in transit | Implemented at edge, planned between services | TLS in Traefik (local cert); mTLS between services = improvement |
| Encryption at rest | Planned | LUKS volumes, out of demo scope |
| Data protection | Implemented | Minimal personal data; no card data stored |
| Anti-abuse | Partially implemented | 1 queue entry/user/event, rate limits, queue cap, friends-only beneficiary; CAPTCHA planned |

### 4.6 Logs, Metrics and Correlation

| Mechanism | Status | Configuration | Verification |
|-----------|--------|-------------|-------------|
| Structured logs | Implemented | JSON with timestamp, service, level, request_id, event_id, hold_id, user hash; Promtail + Loki from both stacks | Follow X-Request-ID across services in Grafana |
| Metrics | Implemented | Prometheus; latency histograms + error counters per route; business metrics: holds_active, seats_sold, queue_length, admitted_users, outbox_lag, dlq_depth, breaker_state | "Sale opening" dashboard |
| Correlation | Implemented | X-Request-ID propagated over HTTP + as correlation_id in events | Same id in reservation, payment logs and payment.completed event |
| Distributed tracing | Planned | OpenTelemetry as extension | — |

### 4.7 Update and Rollback

Implemented: `scripts/upgrade_rollback.sh`; results in `experiment-5-upgrade.md`.

catalog-service v1.0.1 → v1.1.0 (adds optional field `city_name` to GET /v1/events/{id}; backward compatible, additive migration):

1. Build + tag new image
2. Start new replicas with same routing label, one at a time; wait for ready
3. Mark the old ones as draining (`/health/ready` → 503); when the gateway has dropped them, stop them; verify

**Rollback:** start v1.0.1 replicas again, with the same steps; the schema is not downgraded; additive migration doesn't block rollback. Target: 0 5xx errors during switch (M13).

---

## 5. Architectural Decisions (ADR)

| ID | Decision | Constraint | Alternative rejected | Accepted cost |
|----|---------|-----------|---------------------|--------------|
| ADR-01 | reservation-service owns allocation; PostgreSQL atomic UPDATE WHERE status='FREE'; each event has own DB | Hundreds of users request last seat simultaneously | Redis distributed lock (Redlock); shared reservation DB | Writes concentrate in event DB (bottleneck, measured E2); tickets-by-user table + consolidation needed |
| ADR-02 | User chooses specific seats (1–6 contiguous, same row); all or nothing; no seat swap | Product requires people to choose where they sit and sit together | Best-available allocation with seat swaps | More 409 on popular seats; changing seats means cancel + re-hold (counts as attempt, R10) |
| ADR-03 | Virtual queue (Redis) capped at 3× capacity, rate-limited admission, cap on admitted users, admission pass per user/event | 100,000 users at opening (5,000 demo) | Only rate limiting at gateway | Adds waiting + one more component; Redis state volatile (AOF): if lost, users re-enter queue |
| ADR-04 | catalog serves from Redis availability copy fed by events (≤ 5 s), front door carries all browsing | Queries exceed confirmations 40:1+ at peak | Read from reservation DB or shared replica | Seat may show free when already sold (409 on POST /v1/holds); adds event synchronisation |
| ADR-05 | One store per service, own container, private data network; event's reservation DB in event stack | Clear ownership; failing store affects only its service | One PostgreSQL server with logical DBs; shared DB | ~0.4 GB more memory; more containers to operate |
| ADR-06 | Async events with transactional outbox + idempotent consumers | catalog must not fail if reservation is down; payment events must not be lost on crash | Synchronous HTTP calls; distributed transactions (2PC) | Eventual consistency; outbox relay + DLQs must be operated |
| ADR-07 | Checkout: synchronous call to payment + authoritative event + reconciliation; PAYMENT_UNCERTAIN state; declined payment ends hold | Payment timeout leaves uncertain result; 30% simulated declines | Sync call only; external saga orchestrator; keep hold on decline | Extra states + reconciler; user may see "uncertain" for ≤ 120 s; decline = failed attempt |
| ADR-08 | Idempotency-Key backed by unique indexes (one active reservation per buyer and event) | Lost response triggers retry that must not double-charge | Trust client not to retry; exactly-once broker delivery | Key table with 24 h retention; small per-request cost |
| ADR-09 | 1 ticket/person/event; up to 6 beneficiaries (buyer + friends ≥ 24 h before sale); named ticket, no transfer | Prevent scalpers | Real identity verification; transfers with price cap | Doesn't stop fake accounts in demo; a friend can block a slot for 10 min |
| ADR-10 | Short-lived JWT verified locally by each service (RS256 with cached JWKS); reservation keeps local copy of friendships + admissions | Purchase path must not depend on auth/profile/queue per request | Introspection; centralised session; synchronous friendship check | Revocation takes ≤ 15 min; removed friendship may still be accepted briefly |
| ADR-11 | Docker on one Linux host, two Compose stacks (platform + event), Traefik at edge, separate API gateway, event gateway | Brief allows local execution; reproducibility priority | Two VMs; Kubernetes (K3s) with autoscaling | Losing host = total outage; no autoscaling |
| ADR-12 | Capacity provisioned per event before sale (event stack + own DB on dedicated hosts); reactive margin; event settled into common DB after peak | Host takes minutes to provision; each event different size; hot spot must not spread | Purely reactive autoscaling; shared reservation DB | Plan can be wrong (margin covers some); settling pauses admissions briefly; not in demo |
| ADR-13 | Traefik as edge proxy + separate API gateway (2nd Traefik, 2 instances) for per-account limits and event routing | Identity-aware limits + per-event routing must not live in TLS-terminating component | One Traefik for everything; Kong; gateway as library | One more hop; JWT verified by each service, not at the gateway |
| ADR-14 | Identity split: auth-service (credentials, login, tokens) + profile-service (personal data, friends) linked by user.registered | 100,000 logins at opening; Argon2id is CPU-heavy; credentials most sensitive | One identity service; three services with separate registration | One more service + store; profile appears asynchronously after registration |

---

## 6. Validation

7 reproducible experiments against section 1.6 targets. Scripts in `tests/load` and `scripts/`; dataset created on start by the seeder. Results: `results.md` (E1, E2, E3, E6, E7), `experiment-4-access.md` (E4), `experiment-5-upgrade.md` (E5).

| ID | Experiment | Load | Key metrics | Expected result |
|----|-----------|------|------------|----------------|
| E1 | Last seats, concurrency, retries, sell-out | (a) 200 users hold same 6-seat block; (b) 200 users hold random 1–6 seat blocks over 10 free seats; (c) 5 retries with same Idempotency-Key; (d) winners pay; (e) class C event (1,000 seats) sell-out | 201/409 codes, HELD/SOLD seats, tickets per seat/person (SQL), admitted vs cap | (a) exactly one 201; (b) no overlap, ≤ 10 sold, 0 duplicates; (e) 100% capacity sold, 0 seats HELD after expiry (M5, M6, M15, M17) |
| E2 | Traffic peak and scaling | Normal (200 users, 50 req/s) vs peak in phases 10 min: ~1,000 avail req/s → ~1,000 queue polls/s + 80 holds/s (50 admitted) + 25 payments/s. catalog×1/2/4, reservation×1/2 | p50/p95 latency, throughput, errors, CPU, DB locks, queue length; login p95 at 20/s | Catalogue throughput scales; reservation DB = bottleneck for holds; queue meets M14/M15 (M1–M4, M14–M16, M20) |
| E3 | Failure during reservation | (a) psp-sim slow → stop payment during checkout; (b) kill -9 reservation instance during holds; (c) stop event stack with availability queries; (d) stop queue-service | Responses, seat/order states, recovery time, refunds | (a) PAYMENT_UNCERTAIN resolved; late success refunded; (b) retry with same key → same reservation; (c) ≥ 99% avail queries + recovery ≤ 30 s; (d) no queue joins, browsing continues (M9, M10, M12) |
| E4 | Unauthorised access | User B tries to view/cancel A's hold/order/ticket; ordinary user calls manager endpoints; manager acts on another's event; /internal routes; expired/forged tokens | HTTP codes, response bodies, audit logs | 100% rejected (401/403/404); no data leak; no transfer operation (M11) |
| E5 | Update and rollback | catalog v1.0.1 → v1.1.0 under 100 req/s, then rollback to v1.0.1; reservation v1.0.0 → v1.1.0 and back | 5xx errors + latency during switch | 0 5xx errors from switch; rollback without data loss (M13) |
| E6 | Hold expiry and attempts | Hold duration reduced to 30 s; no payment; then declined payments until 3rd attempt | Time until seat FREE, attempt count, pass state, user queue position | Seats free ≤ 15 s after expiry; after 3rd failed attempt → back of queue (M8) |
| E7 | Availability staleness | Seat purchases + availability query every 500 ms | Δ between state change and reflection in GET /availability | p99 ≤ 5 s (M7) |

**Feasibility notes:**
- Load generator runs on a second machine whenever possible; shared-host runs recorded with CPU quota.
- 5,000 test users, created only for the load tests; their JWTs are signed by the generator with the key of auth-service.
- Real-context features (event stack on dedicated hosts, event settling, M18, M19) not verified in demo.
- Section 1.6 values are targets; adjusted after smoke test with recorded differences.

---

## 7. As Built: Differences from Version 1.5

Each decision, with its reason, is in [`decisions.md`](decisions.md). Integration of the services: [`integration-inventory.md`](integration-inventory.md).

### 7.1 Changed

| Topic | Version 1.5 | Built | Why |
|---|---|---|---|
| User token | Signature not verified in the demo | RS256 verified by every service | E4 and M11 ask for forged tokens to be rejected |
| Admission messages | Not listed for queue-service | `admission.granted/ended`, `hold.created` | reservation checks the pass without calling queue on the purchase path |
| Buying again | One confirmed purchase per buyer and event, for ever (I3) | Allowed once all its tickets are cancelled (IMP-57) | The seats are back on sale and the money refunded |
| Passwords | No rule stated | 10 to 128 characters with an uppercase letter, a number and a special character (IMP-56) | Stricter accounts; the demo ones are exempt |
| Cap of admitted users | Admitted users | Active passes, counted in Redis | The counter cannot drift from the passes |
| reservation-service | One process per instance | Two API instances and a `reservation-worker` | The consumers and loops took the CPU of the API (E2) |
| queue-service | 1 instance | 2 instances, one admission worker at a time | One process did not reach the polling load |
| payment-service | 1 instance | 3 instances | One is overloaded at 30 to 35 payments/s and the circuit breaker stops every payment for 30 s (E1 e) |
| Call to payment | 1.4 s per attempt | 1.2 s per attempt | Three attempts and their waits must fit in the 5 s of the client |
| Prices | — | `event.prices_changed`; the price paid is kept per seat | R14 needs the new price in reservation, and refunds the old one |
| Availability route | Redis and database in each query | Each instance reuses its last answer for 0.5 s | M1 at 1,000 queries per second |
| End of the sale | `CLOSED` was automatic, without saying when | R16: at the start of the event, checked by reservation too | catalog closes within 30 s, or later if it or RabbitMQ is down; holds could be paid after the start |
| Venues | Classes of 20,000, 5,000 and 1,000 seats | Four per city: 20,000 (grand stadium), 5,448 (stadium), 1,945 (auditorium) and 900 (theater) | The demo also shows a medium size |
| Zones of the largest venue | 6 | 6 prices, split into 54 sections (up to 519 seats), which are the zones of the API | A seat map of 3,300 seats cannot be used on a screen |
| Update | v1.0.0 → v1.1.0 | v1.0.1 → v1.1.0, draining the old instances | v1.0.0 lost some requests (`experiment-5-upgrade.md` §4) |

### 7.2 Smaller than planned

| Topic | Planned | Built |
|---|---|---|
| Load of the largest venue | Sales of 20,000 seats | The venue exists and is on sale, but the load tests use events of 5,000 and 1,000 seats |
| Load generator | Second machine | Same computer, with a CPU quota |
| Queue under the largest load | M14 and M16 with 10,000 waiting | Not met on one laptop, not even with more instances (errors go from 15 % to 1 %) |
| Backup | Daily, to an external volume | `deploy/backup.sh`, run by hand or from a scheduler the operator sets up |

### 7.3 Planned, not implemented

Autoscaling and one event stack per event on its own hosts (ADR-12), the common tickets view and the settling of the event, mTLS between services,
encryption at rest, distributed tracing, CAPTCHA, rotation of the signing key, and login limits shared between several auth-service instances.
M18 and M19 belong to the real context and are not verified.

Details of version 1.5 that were not built, found in the audit of 2026-12-29 (`../audith/change-audit.md`): an alert and a resend script for the
messages in the DLQ (the metric is on the dashboard and the README explains how to look at them); the deny list to block an account at once
(its token is valid for up to 15 min); a maximum request size and a cap of simultaneous requests per instance (there are limits per IP, per
account and of database connections); a 504 from the gateways after 5 s (the web client applies the 5 s); the metric
`availability_staleness_seconds` (the age is measured in E7); images for arm64; and friends by internal code (only by email).
