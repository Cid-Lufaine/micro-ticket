# Work plan — final delivery

Date: 2026-12-28. Two people: **Mario** and **mike**. Sources: the course brief (`docs/enunciado-proyecto-01.pdf`,
summary in `referencia-grupo/PROJECT_REQUIREMENTS.md`), the SAD use cases UC01–UC23 and rules R1–R15
(`docs/SAD.md`), and the integration inventory (`docs/inventario-integracion.md`).

Each task has one owner, the files it touches, what it depends on and a check that says it is done.
Tick the box when the task is merged into `main`.

## 1. What already works

Verified on 2026-12-28 with both stacks running (H0, H6, a purchase on a catalog event, every test suite green).

| Area | Done | Service |
|---|---|---|
| UC01–UC02 | Public catalogue: cities, venues, events (by city, keyset pagination), venue/event plan, availability fed by reservation through RabbitMQ, browsing works without Redis | catalog |
| UC03–UC05 | Register, verify (assumed), log in, refresh, log out, change and reset password, JWKS | auth |
| UC06, UC23 | Profile, friend requests by email (R4 limit, R5 invitations), accept, remove; `user.registered` consumer | profile |
| UC07–UC08 | Virtual queue, admission passes, leave, re-entry (R8) | queue |
| UC09–UC13, UC15 | Holds 1–6 contiguous seats for friends (R6, R7), checkout, uncertain payments, orders, my tickets, cancel hold (R10) | reservation, payment, psp-sim |
| UC16, UC17 | Manager creates events (R13), publishes, pauses, resumes, closes, cancels (status machine) | catalog |
| UC21, UC22 | Hold expiry sweeper, payment reconciliation | reservation |
| Contracts | OpenAPI for every public and internal route; JSON Schema for every message; contract tests | contracts, libs |
| Operations | Two Compose stacks, a database per service, gateways, health checks, metrics, logs, Grafana, CI (`.github/workflows/ci.yml`), one-click start on Windows, setup guide in `README.md` | deploy |
| Experiments | E1 last seat, E2 peak (1 vs 2 instances), E3 failure during payment: results in `docs/resultados-fase-5.md` (measured **before** catalog/profile joined) | tests/load |
| Web client | Catalogue home (catalog + profile, no demo file), queue, seat map, checkout, order, my tickets, account screens | web-client |

## 2. What is missing

| Gap | Required by |
|---|---|
| Cancel a ticket (holder, up to 48 h before; seat back to sale; refund) | UC14, R12 |
| Cancelling an event refunds every sold ticket | UC19, R15 |
| Prices editable while **PAUSED** (catalog only allows DRAFT today), pausing only until 48 h before the event, new prices reaching reservation | UC18, R14 |
| Manager sees own events with free/held/sold per zone | UC20 |
| Catalogue filters by venue class and date | UC01 |
| Manager console, profile and friends screens in the web client | brief §1 (demonstration client) |
| profile fixes: cursor pagination, invalid cursor → 500, race on the 50-friend limit | R4, contract quality |
| Update and rollback experiment between two tagged versions | brief §3, experiment 5 |
| Unauthorised-access experiment written up (other user's ticket/hold, manager routes with a user token) | experiment 4 |
| Experiments E1–E3 re-run on the integrated stack | brief §4 |
| SAD updated to what was built (integration, deviations, implemented vs planned) | brief §2 |
| Operations guide: scaling instances, diagnosing a down service, logs and metrics | brief §3 |
| 500-user seed from the group; remove `referencia-grupo/` | — |
| Translate the remaining Spanish (code comments, tests, scripts, web client, docs) | final app in English |
| Presentation: each person explains their part and its interactions | brief §6 |

## 3. Avoiding conflicts

**Ownership.** Every folder has one owner. The other person may change it only through a small branch that the
owner reviews.

| Owner | Folders |
|---|---|
| Mario | `services/catalog-service`, `services/reservation-service`, `services/queue-service`, `deploy/`, `tests/load`, `tests/invariants`, `scripts/` (except the seed) |
| mike | `services/profile-service`, `services/auth-service`, `services/payment-service`, `services/psp-sim`, `web-client/` (new screens), `scripts/seed*` |

**Shared files** (everyone needs them; change them in a branch of their own, merged quickly, before the work that
uses them):

| File | Rule |
|---|---|
| `contracts/openapi/ticketguard-v1.yaml`, `contracts/events/*` | Contract first: one small branch with only the contract change and its line in `docs/decisiones-fila-venta.md`; merge it before the code |
| `deploy/platform/rabbitmq/definitions.json`, `deploy/platform/api-gateway/routes.yaml`, `deploy/platform/compose.yaml` | Mario applies the change; mike asks for it in the task |
| `web-client/public/js/core.js`, `css/app.css` | One branch "header links + shared helpers" by mike; after that only additions at the end of the file |
| `scripts/seeder.py` | Mario; mike adds the 500-user seed as a **separate** script the seeder calls |
| `docs/` | Each person writes their own section; the SAD is split by chapter (task D1) |

**Branches.** One branch per task, named after its id (`m3-ticket-cancel`, `k2-friends-screen`). Before starting,
update from `main`; keep a branch to a few days; open a pull request to `main` and the other person merges it.
Run the suite of the service you changed (`docker compose -f services/<service>/compose.test.yaml run --rm --build
tests`) before the pull request; CI runs everything.

## 4. Tasks

Ids: **M** = Mario, **K** = mike, **D** = shared at the end. Tasks in the same block can be done at the same time.

### Block 1 — contracts (first week, small, unblock everything else)

- [x] **M1. Contracts for the missing rules** (branch `m1-contracts`). OpenAPI: `POST /v1/tickets/{id}/cancel`
  (UC14), `GET /v1/manager/events/{id}/sales` in reservation (UC20), catalog manager actions as in SAD 3.2
  (`/publish`, `/prices`, `/pause`, `/resume`, `/cancel`; CLOSED automatic). Messages `ticket.cancelled` and
  `event.prices_changed`. Recorded in `docs/decisiones-fila-venta.md`. **Queues/bindings are not in M1**: the
  topology test requires each queue to match its consumer's handlers, so each binding goes in with its consumer
  (M3 queue, M5 reservation, K2 payment).
- [ ] **K1. profile fixes.** Keyset cursor on (`since`, id) / (`created_at`, id); invalid cursor → 422
  `invalid_cursor`; lock both users' rows (or a single `SELECT … FOR UPDATE`) when accepting so the 50-friend limit
  holds under concurrency, with a test against PostgreSQL. *Files:* `services/profile-service`. *Depends on:* —.

### Block 2 — features (in parallel; each person stays in their folders)

- [x] **M2. Catalog manager actions** (branch `m2-catalog-actions`). The M1 routes: prices in DRAFT and PAUSED (`prices_locked` otherwise,
  `event.prices_changed` when PAUSED), pause refused within 48 h (`pause_window_closed`), publish, resume, cancel
  (202); PATCH keeps descriptive fields only; a job closes events when they start; remove `event_published`.
  Update the seeder (it publishes with PATCH). *Files:* `services/catalog-service`, `scripts/seeder.py`.
  *Depends on:* M1.
- [x] **M3. Ticket cancellation (UC14, R12)** (branch `m3-ticket-cancel`). Holder only, up to `cancellation_window_hours` before the event;
  seat back to FREE; `ticket.cancelled` through the outbox; availability updated. *Files:*
  `services/reservation-service`. *Depends on:* M1.
- [ ] **M4. Event cancellation refunds (UC19, R15).** On `event.status_changed` CANCELLED, reservation cancels every
  sold ticket and emits `ticket.cancelled` for each; queue closes (already done). *Files:* reservation. *Depends on:* M3.
- [ ] **M5. Prices reach reservation.** Consume `event.prices_changed`; new holds use the new price.
  *Files:* reservation. *Depends on:* M1, M2.
- [ ] **M6. UC20 and UC01.** `GET /v1/manager/events/{id}/sales` in reservation (owner from event.published;
  gateway rule by `X-Event-ID`); catalogue filters `venue_class`, `from`, `to`. *Files:* reservation, catalog,
  `routes.yaml`. *Depends on:* M1.
- [ ] **K2. Refund consumer (R12, R15).** payment consumes `ticket.cancelled` (schema in
  `contracts/events/ticket.cancelled.v1.schema.json`) and refunds `refund_amount_minor` of the order's payment
  (found by `order_id`), idempotently per `ticket_id`: one order can hold several tickets, so refunds are partial.
  Add the binding `ticket.cancelled` → `payment-service.events` in `definitions.json` with the handler. *Files:* `services/payment-service`.
  *Depends on:* M1 (contract only; can be tested with a hand-made message before M3 is merged).
- [ ] **K3. Web client: shared header and helpers.** Links to Profile, Friends and Manager (only for `role=manager`)
  in `core.js`. Small, merge early. *Files:* `web-client/public/js/core.js`, `css/app.css`.
- [ ] **K4. Web client: profile and friends screens** (`profile.html`, `friends.html`, their `js/`), porting
  `referencia-grupo/web-client-p4` to the real routes. *Depends on:* K3.
- [ ] **K5. Web client: manager console** (`manager.html`, `js/manager.js`): create event (city → venue → date,
  prices), publish, pause/resume, change prices, cancel, totals. Use the M1 routes (`/publish`, `/prices`, `/pause`,
  `/resume`, `/cancel`, reservation's `/sales`), not `PATCH` with a status. *Depends on:* K3; totals need M6, prices in PAUSED
  need M2 (build the screen first against what exists).
- [ ] **K6. 500-user seed** as `scripts/seed_users.py`, called by the seeder; delete `referencia-grupo/` once K4,
  K5 and K6 are merged. *Depends on:* —.
- [x] **M7. Web client reads catalog and profile** (done 2026-12-28, before the first commit). The home page is
  the catalogue (design of the group's catalog page, TicketGuard brand): list with city and genre filters, detail
  with prices, live availability and the venue plan, "Join the queue" into the purchase flow. Every purchase
  screen reads the event and plan from catalog and the user's name and friends from profile (`core.js`).
  `genre` added to catalog events. `demo.json` moved to `scripts/out/demo/` (tests only; it was public before).
  Demo friendships dated 30 days ago by `profile-demo-seed`. Left for **M6**: venue class and date filters.
- [ ] **M8. Ticket cancel button** in `tickets.html` / `tickets.js`. *Depends on:* M3.

### Block 3 — evidence (after block 2 is merged)

- [ ] **M9. Update and rollback experiment.** Tag two versions (e.g. `v1.0.0` and `v1.1.0` with an additive
  migration in reservation); script `scripts/upgrade_rollback.sh` that upgrades one service with traffic running and
  rolls back; measure downtime, in-flight holds and API compatibility; write-up. *Files:* `scripts/`, `docs/`.
- [ ] **M10. Re-run E1–E3 on the integrated stack** (`tests/load/run.sh`) and update `docs/resultados-fase-5.md`.
- [ ] **K7. Unauthorised-access experiment.** Script and write-up: read/cancel another user's hold, ticket and order
  (404), manager routes with a `user` token (403), another manager's event (404), friend data of another user.
  *Files:* `scripts/verify_access.sh`, `docs/`.
- [ ] **K8. Operations guide** in the README: scale a service (`--scale reservation-service=3`), diagnose a down
  service (health, logs in Grafana/Loki, DLQ), `down` vs `down -v`.

### Block 4 — final (together, short branches, one folder at a time)

- [ ] **D1. SAD update.** Mario: chapters on catalog, queue, reservation, deployment and experiments; mike: auth,
  profile, payment, security and the access experiment. Mark implemented vs planned.
- [ ] **D2. Translation to English.** Each person translates **their own folders** (table in §3). Shared files last,
  one at a time: `docs/` (except the SAD) Mario, `web-client` texts mike. Then merge `INICIO.md` into the README.
- [ ] **D3. Presentation and demo script.** End-to-end journey, peak measurement, failure and recovery, access denial;
  each person presents their services and how they talk to the others.

## 5. Order at a glance

```
Block 1   M1 contracts ──────────────┐            K1 profile fixes
Block 2   M2 R14 ─ M5 prices         │            K2 refunds (needs M1)
          M3 ticket cancel ─ M4 ─ M8 │            K3 header ─ K4 profile/friends
          M6 totals/filters          │                     └─ K5 manager console (uses M2, M6)
          M7 client reads catalog (done)          K6 500-user seed
Block 3   M9 upgrade/rollback · M10 E1–E3         K7 access experiment · K8 operations guide
Block 4   D1 SAD · D2 translation · D3 presentation (both)
```
