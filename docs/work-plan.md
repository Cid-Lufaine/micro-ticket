# Work plan — final delivery

Date: 2026-12-28. Two people: **Mario** and **mike**. Sources: the course brief (`docs/project-brief.pdf`,
summary in `docs/PROJECT_REQUIREMENTS.md`), the SAD use cases UC01–UC23 and rules R1–R15
(`docs/SAD.md`), and the integration inventory (`docs/integration-inventory.md`).

Each task has one owner, the files it touches and what it depends on. **The status board (§1) is the only place that
says whether a task is done**: update its row in the same branch that finishes the task.

## 1. Status board

Findings (G, N) are explained in [`compliance-review.md`](compliance-review.md). Status: ✅ done (merged into `main`) ·
🔄 in progress · ⬜ pending · 💬 needs a decision from both. Task ids M1–M20 are not the SAD targets M1–M20.

| Task | What it fixes | Findings | Owner | Status | Done on |
|---|---|---|---|---|---|
| M1 | Contracts for the missing rules | — | Mario | ✅ | 2026-12-28 |
| M2 | Catalog manager actions (publish, prices, pause, resume, cancel) | — | Mario | ✅ | 2026-12-28 |
| M3 | Holder cancels a ticket (refund still depends on K2) | — | Mario | ✅ | 2026-12-28 |
| M7 | Web client reads catalog and profile | — | Mario | ✅ | 2026-12-28 |
| M4 | Cancelling an event cancels its sold tickets | G2 | Mario | ✅ | 2026-12-28 |
| M5 | New prices reach reservation; refunds use the price paid | G3, N11 | Mario | ✅ | 2026-12-28 |
| M6 | Sales totals per zone; catalogue filters by class and date | G4, G5 | Mario | ✅ | 2026-12-28 |
| M8 | Ticket cancel button | G6 | Mario | ✅ | 2026-12-28 |
| M9 | Update and rollback experiment (E5) | G7 | Mario | ✅ | 2026-12-29 |
| M10 | E1–E3 on the integrated stack, plus E7 and catalogue load | G9, G10 | Mario | ✅ | 2026-12-29 |
| M11 | Verify the user token signature | N1 | Mario | ✅ | 2026-12-29 |
| M12 | `stale` after 30 s; seat states in the public seat map | N3, N6 | Mario | ✅ | 2026-12-29 |
| M13 | `event_date` must match `starts_at`; paginated manager list | N4, N7 | Mario | ✅ | 2026-12-28 |
| M14 | Per-IP rate limit at the edge | N5 | Mario | ✅ | 2026-12-29 |
| M15 | Lint in CI; database backup and restore script | N9 | Mario | ✅ | 2026-12-29 |
| M16 | reservation performance (proposals in `results.md` §5) | G9 | Mario | ✅ | 2026-12-29 |
| M17 | Venue of 20,000 seats in each city, with its events | N10 | Mario | ✅ | 2026-12-29 |
| M18 | The map shows how full each section is; the seats are sent only for the chosen one | — | Mario | ✅ | 2026-12-29 |
| M19 | Shop filters: the four types of venue, and only valid date ranges from today on | — | Mario | ✅ | 2026-12-29 |
| M20 | Demo seats taken by demand (near the stage and cheapest first); R16: no sale once the event has started | — | Mario | ✅ | 2026-12-29 |
| M21 | Sections with a floor letter (A01), rows as letters, green occupancy gradient in the light theme | — | Mario | ✅ | 2026-12-29 |
| M23 | Seed scripts of the famous users and the artist concerts: they work on Windows and fill the seats by demand | — | Mario | ✅ | 2026-12-29 |
| M25 | The friend menus of the seat map no longer close by themselves every 5 s; PR #7 combined with `main` | — | Mario | ✅ | 2026-12-29 |
| M26 | Review of the second part of PR #7: unanswered requests can be renewed and do not reveal a rejection; role tests in queue, reservation, catalog and auth | R17, R18 | Mario | ✅ | 2026-12-29 |
| M27 | End of the queue when the last ticket is sold: notice page that closes after one minute, queue emptied; the 18 events on start | R19 | Mario | ✅ | 2026-12-29 |
| M28 | Load round with the whole machine at 80 % approval: comparison with 1.2.0, one or three payment instances, the 1,000 seats sold, the notice to those left in the queue, and one instance killed on purpose (E3e, E3f) | M14, M16, M17 | Mario | ✅ | 2026-12-30 |
| M29 | Three payment-service instances in the normal configuration (IMP-55); a payment cut while connecting no longer gives a 500 | M3, M16 | Mario | ✅ | 2026-12-30 |
| K1 | profile fixes: cursors, friend limit race, request edge cases | N8 | mike | ✅ | 2026-12-28 |
| K2 | **Refund consumer, and refund what was already cancelled** | G1, G2, N2 | mike | ✅ | 2026-12-29 |
| K3 | Web client: shared header and helpers | G6 | mike | ✅ | 2026-12-28 |
| K4 | Web client: profile and friends screens | G6 | mike | ✅ | 2026-12-28 |
| K5 | Web client: manager console | G6 | mike | ✅ | 2026-12-29 |
| K6 | 500-user seed; remove `referencia-grupo/` | — | mike | ✅ | 2026-12-28 |
| K7 | Unauthorised-access experiment (E4) | G8 | mike | ✅ | 2026-12-28 |
| K8 | Operations guide | G11 | mike | ✅ | 2026-12-28 |
| K9 | New theme, top bar, quick demo accounts, 1,000 famous users and 120 artist managers (PR #4, #5) | — | mike | ✅ | 2026-12-29 |
| K10 | Reject a friend request, separate views for users and managers, no rejoining the queue after buying, 12 artist concerts (PR #6) | — | mike | ✅ | 2026-12-29 |
| K13 | Famous users created through the services from the first start, some with recent friendships (PR #7) | — | mike | ✅ | 2026-12-29 |
| K11 | **Managers and purchases**: only user accounts can queue, buy and have friends, enforced in the services; new role `artist` (PR #7) | R17 | mike | ✅ | 2026-12-29 |
| K12 | **Repeated friend requests**: at most 5 in 24 h and one per recipient, without revealing the answer (PR #7) | R18 | mike | ✅ | 2026-12-29 |
| K14 | New storefront: featured carousel, demand ranking, genre images, seat map with section tiles and a payment bar, simulated card form, redesigned tickets, in-page confirmations and "?" notes (PR #9, #10) | — | mike | ✅ | 2027-01-01 |
| K15 | Optional local certificate so that the browser trusts `https://localhost` (`deploy/tls-setup.sh`, PR #11) | — | mike | ✅ | 2027-01-01 |
| M30 | Documents brought up to date with PR #8 to #11; browser test H4 adapted to the new seat map and confirmations | — | Mario | ✅ | 2027-01-01 |
| K16 | Buying again after cancelling every ticket, password rules, prices by tier and a card form that has to be complete (PR #12) | — | mike | ✅ | 2027-01-01 |
| M31 | Contract and documents brought up to date with PR #12 (IMP-56, IMP-57, LIM-8); a clean installation works again: the seeders no longer use the public registration, which rejects the demo password | — | Mario | ✅ | 2027-01-01 |
| M32 | Demo of the queue at human speed (`scripts/demo.sh`); restore sends the cancelled tickets again; certificate script on Windows | — | Mario | ✅ | 2027-01-01 |
| M34 | Demo of the queue in the slides and the script, with Carla buying for a fourth friend | — | Mario | ✅ | 2027-01-01 |
| M35 | Drawing of the navigation flow and the instances of each service; SAD 4.2 with all the replicas | — | Mario | ✅ | 2027-01-02 |
| M36 | Simulated email and ID check kept in the account; only verified friends of 24 h or more are offered in the map; test accounts created with it done; browser tests and demo adapted (PR #14) | — | Mario | ✅ | 2027-01-02 |
| M37 | The check is no longer part of the queue demo: Carla is created verified, and verifying is a separate scenario | — | Mario | ✅ | 2027-01-02 |
| D1 | SAD update, including deviations | G11, N10 | both | ✅ | 2026-12-29 |
| D2 | Translation to English | — | both | ✅ | 2026-12-29 |
| D3 | Presentation and demo script (written; the rehearsal is left) | — | both | 🔄 | |

### Morning notes (2026-12-29) — read before starting

Everything that was pending for both of us was done during the night. `main` is up to date and is tagged `v1.2.0`.

**To update your copy:** `git checkout main`, `git pull`, then `start.cmd` (Linux: `bash deploy/up.sh`). Your data is kept; the
first start rebuilds the images and takes several minutes. A branch of yours that is not merged yet will conflict with the
translation: tell Mario before rebasing it.

**What changed for you**

1. **Everything is in English now** (D2): code, tests, web client and documents. Renamed: `iniciar.cmd` → `start.cmd`, `detener.cmd` →
   `stop.cmd`, `reiniciar-datos.cmd` → `reset-data.cmd`, `scripts/nuevo-evento.sh` → `scripts/new-event.sh`. In `docs/`:
   `decisiones-fila-venta.md` → `decisions.md`, `resultados-fase-5.md` → `results.md`, `inventario-integracion.md` →
   `integration-inventory.md`, `diseno-*` → `design-*`. `INICIO.md` is now part of the README.
2. **Demo accounts:** `gerente@` is now `manager@ticketguard.test` and `sinverificar@` is `unverified@ticketguard.test`. The next start creates
   them, with three new events; the old accounts stay.
3. **Your folders were touched**: `profile`, `auth`, `payment` and `web-client` were translated, and in all of them the token signature is now
   verified (M11): a token made by hand gets 401. To make a valid one: `bash scripts/run.sh token --user <name>`.
4. `referencia-grupo/` is deleted (K6); it can be recovered from git.
5. **Update and rollback** (M9): `docs/experiment-5-upgrade.md`. **Measurements** (M10): `docs/results.md`, first section.
   Every target it measures is met except two: M14 (queue at 1,000 polls/s; it holds up to 550) and M16 with 10,000 people waiting. They stay as
   known limits; do not present them as met. M17 (sell-out) is met since M28: 1,000 of 1,000 in 21 runs, after correcting the simulated buyer.

6. **New after the tag `v1.2.0`** (M17): a venue of 20,000 seats in each city and three events in them (World Tour, Northern Rock Fest, Latin
   Legends). The next `start.cmd` adds them to your data by itself.
7. **`web-client` changed again** (M18): the venue map draws one shape per section, and `loadEvent` no longer brings the seats: use `loadZone`.
   `seatIndex` is gone and `seatLabel` takes the event.

**For mike to review (2026-12-29, afternoon).** All of it is in `main`, one merge commit per task; reasons in the contract table of
`decisions.md` (rows M18 to M21).

| Task | What to look at | Where |
|---|---|---|
| M18 | Your theme was kept whole. On top of it only the rules of the map and of the section buttons changed: each section is coloured by how full it is, and its seats are requested when it is chosen (opening the map and one section: 1,262 KB before, 53 KB now) | `web-client/public/css/app.css`, `js/venue.js`, `js/seats.js` |
| M19 | The shop filters by type of venue (four) and only accepts valid dates from today on. Past concerts are no longer listed | `js/home.js` |
| M20 | **New rule R16**: no ticket is sold once the event has started. Demo seats are taken by demand, not evenly | SAD 1.3, `reservation-service/app/holds.py`, `scripts/catalog.py` |
| M21 | Sections read A01, B01, C01 and rows A to Z; the ids did not change. Green gradient in the light theme, violet in the dark one | `js/core.js` (`rowName`), `catalog-service/app/layouts.py` |

To see it as a new installation: `reset-data.cmd` (Linux: `bash deploy/reset-data.sh`). **It deletes every account, purchase and event of your
computer.** Without it, your old events keep their even occupancy.

**Famous users (PR #5 to #7), agreed with mike:** the start of the platform now creates them (`SEED_USERS`, 500 accounts by default)
through the APIs of auth and profile, without writing into their databases. The eight quick accounts of the login page exist from the
first start. Part of the friendships are 4 hours old on purpose, to show R4: those friends appear blocked in the seat map.
Optional: `seed_famous_db.py` (all 1,135 accounts) and `seed_events_tickets.py` (12 concerts and sold tickets); see the README.
A computer that ran the old `seed_famous_db.py` must reset its data: the new friendships would be added to the old ones (R4, 50 at most).
The reset is also needed for the artists to get their new role: the accounts created before stay as managers.

**What is left, and needs people**

| What | Who |
|---|---|
| Read the slides (`docs/slides.html`) and the script (`docs/presentation.md`), and agree who presents each part | both, and the rest of the group |
| Rehearse the whole demo once on the computer that will be used (its commands were tried one by one, not the full sequence) | both |
| Read SAD section 7 (what was built differently) and object now if something is wrong | both |
| Check on GitHub that the CI run of `main` is green: it could not be checked from here | either |
| mike: read the translation of your screens and services | mike |

## 2. What already works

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
| Experiments | E1 last seat, E2 peak (1 vs 2 instances), E3 failure during payment: results in `docs/results.md` (measured **before** catalog/profile joined) | tests/load |
| Web client | Catalogue home (catalog + profile, no demo file), queue, seat map, checkout, order, my tickets, account screens | web-client |

## 3. What is missing

Nothing of the brief is open in the code. What stays out on purpose is in SAD section 7; the targets that are not met, in
`docs/results.md`. The list of gaps this section used to hold is in the history of git and in `compliance-review.md`.

## 4. Avoiding conflicts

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
| `contracts/openapi/ticketguard-v1.yaml`, `contracts/events/*` | Contract first: one small branch with only the contract change and its line in `docs/decisions.md`; merge it before the code |
| `deploy/platform/rabbitmq/definitions.json`, `deploy/platform/api-gateway/routes.yaml`, `deploy/platform/compose.yaml` | Mario applies the change; mike asks for it in the task |
| `web-client/public/js/core.js`, `css/app.css` | One branch "header links + shared helpers" by mike; after that only additions at the end of the file |
| `scripts/seeder.py` | Mario; mike adds the 500-user seed as a **separate** script the seeder calls |
| `docs/` | Each person writes their own section; the SAD is split by chapter (task D1) |

**Branches.** One branch per task, named after its id (`m3-ticket-cancel`, `k2-friends-screen`). Before starting,
update from `main`; keep a branch to a few days; open a pull request to `main` and the other person merges it.
Run the suite of the service you changed (`docker compose -f services/<service>/compose.test.yaml run --rm --build
tests`) before the pull request; CI runs everything.

## 5. Tasks

Ids: **M** = Mario, **K** = mike, **D** = shared at the end. Tasks in the same block can be done at the same time.

### Block 1 — contracts (first week, small, unblock everything else)

- **M1. Contracts for the missing rules** (branch `m1-contracts`). OpenAPI: `POST /v1/tickets/{id}/cancel`
  (UC14), `GET /v1/manager/events/{id}/sales` in reservation (UC20), catalog manager actions as in SAD 3.2
  (`/publish`, `/prices`, `/pause`, `/resume`, `/cancel`; CLOSED automatic). Messages `ticket.cancelled` and
  `event.prices_changed`. Recorded in `docs/decisions.md`. **Queues/bindings are not in M1**: the
  topology test requires each queue to match its consumer's handlers, so each binding goes in with its consumer
  (M3 queue, M5 reservation, K2 payment).
- **K1. profile fixes.** Keyset cursor on (`since`, id) / (`created_at`, id); invalid cursor → 422
  `invalid_cursor`; lock both users' rows (or a single `SELECT … FOR UPDATE`) when accepting so the 50-friend limit
  holds under concurrency, with a test against PostgreSQL. Also (N8): a request to oneself and two crossed
  requests must not end in a 500. *Files:* `services/profile-service`. *Depends on:* —.

### Block 2 — features (in parallel; each person stays in their folders)

- **M2. Catalog manager actions** (branch `m2-catalog-actions`). The M1 routes: prices in DRAFT and PAUSED (`prices_locked` otherwise,
  `event.prices_changed` when PAUSED), pause refused within 48 h (`pause_window_closed`), publish, resume, cancel
  (202); PATCH keeps descriptive fields only; a job closes events when they start; remove `event_published`.
  Update the seeder (it publishes with PATCH). *Files:* `services/catalog-service`, `scripts/seeder.py`.
  *Depends on:* M1.
- **M3. Ticket cancellation (UC14, R12)** (branch `m3-ticket-cancel`). Holder only, up to `cancellation_window_hours` before the event;
  seat back to FREE; `ticket.cancelled` through the outbox; availability updated. *Files:*
  `services/reservation-service`. *Depends on:* M1.
- **M4. Event cancellation refunds (UC19, R15).** On `event.status_changed` CANCELLED, reservation cancels every
  sold ticket and emits `ticket.cancelled` for each; queue closes (already done). *Files:* reservation. *Depends on:* M3.
- **M5. Prices reach reservation.** Consume `event.prices_changed`; new holds use the new price. The price paid is
  kept per sold seat, so a later refund does not use the new price (N11).
  *Files:* reservation. *Depends on:* M1, M2.
- **M6. UC20 and UC01.** `GET /v1/manager/events/{id}/sales` in reservation (owner from event.published;
  gateway rule by `X-Event-ID`); catalogue filters `venue_class`, `from`, `to`. *Files:* reservation, catalog,
  `routes.yaml`. *Depends on:* M1.
- **K2. Refund consumer (R12, R15).** payment consumes `ticket.cancelled` (schema in
  `contracts/events/ticket.cancelled.v1.schema.json`) and refunds `refund_amount_minor` of the order's payment
  (found by `order_id`), idempotently per `ticket_id`: one order can hold several tickets, so refunds are partial.
  Add the binding `ticket.cancelled` → `payment-service.events` in `definitions.json` with the handler. **Already cancelled tickets** (N2): their messages
  were published before the queue existed. After deploying, publish them again from reservation-db:
  `UPDATE outbox SET published_at = NULL WHERE type = 'ticket.cancelled'` (safe to repeat: the consumer is idempotent).
  *Files:* `services/payment-service`.
  *Depends on:* M1 (contract only; can be tested with a hand-made message before M3 is merged).
- **K3. Web client: shared header and helpers.** Links to Profile, Friends and Manager (only for `role=manager`)
  in `core.js`. Small, merge early. *Files:* `web-client/public/js/core.js`, `css/app.css`.
- **K4. Web client: profile and friends screens** (`profile.html`, `friends.html`, their `js/`), porting
  `referencia-grupo/web-client-p4` to the real routes. *Depends on:* K3.
- **K5. Web client: manager console** (`manager.html`, `js/manager.js`): create event (city → venue → date,
  prices), publish, pause/resume, change prices, cancel, totals. Use the M1 routes (`/publish`, `/prices`, `/pause`,
  `/resume`, `/cancel`, reservation's `/sales`), not `PATCH` with a status. The event list comes in pages
  (`next_cursor`), and `event_date` is the local day (UTC-6) of `starts_at` (M13). *Depends on:* K3; totals need M6, prices in PAUSED
  need M2 (build the screen first against what exists).
- **K6. 500-user seed** as `scripts/seed_users.py`, called by the seeder; delete `referencia-grupo/` once K4,
  K5 and K6 are merged. *Depends on:* —.
- **M7. Web client reads catalog and profile** (done 2026-12-28, before the first commit). The home page is
  the catalogue (design of the group's catalog page, TicketGuard brand): list with city and genre filters, detail
  with prices, live availability and the venue plan, "Join the queue" into the purchase flow. Every purchase
  screen reads the event and plan from catalog and the user's name and friends from profile (`core.js`).
  `genre` added to catalog events. `demo.json` moved to `scripts/out/demo/` (tests only; it was public before).
  Demo friendships dated 30 days ago by `profile-demo-seed`. Left for **M6**: venue class and date filters.
- **M8. Ticket cancel button** in `tickets.html` / `tickets.js`. *Depends on:* M3.
- **M11. Verify the user token signature (N1).** auth-service already signs with RS256 and publishes its JWKS; the
  shared library would verify with it, caching the keys. It changes SAD 4.5, and the load tests and stubs use
  unsigned tokens, so **both agree first**; the decision goes in `docs/decisions.md`. K7 depends on it.
  *Files:* `libs/ticketguard-common`, `deploy/`, `scripts/`, `tests/load`.
- **M12. Honest availability (N3, N6).** `stale: true` when `as_of` is older than 30 s, with a periodic refresh from
  reservation; seat states in the public zone seat map. *Files:* catalog, reservation.
- **M13. Catalog rules (N4, N7).** Reject an `event_date` that is not the day of `starts_at`; cursor in
  `GET /v1/manager/events`. *Files:* `services/catalog-service`, contract.
- **M14. Per-IP rate limit (N5)** in the edge Traefik, configurable because the load generator uses one address.
  *Files:* `deploy/platform`.
- **M15. Lint and backup (N9).** A lint job in CI; `deploy/backup.sh` and its restore, tested. *Files:* CI, `deploy/`.
- **M16. reservation performance (G9).** Apply the proposals of `docs/results.md` §5 before M10 and measure
  again. *Files:* `services/reservation-service`, `deploy/event`.

### Block 3 — evidence (after block 2 is merged)

- **M9. Update and rollback experiment.** Tag two versions (e.g. `v1.0.0` and `v1.1.0` with an additive
  migration in reservation); script `scripts/upgrade_rollback.sh` that upgrades one service with traffic running and
  rolls back; measure downtime, in-flight holds and API compatibility; write-up. *Files:* `scripts/`, `docs/`.
- **M10. Re-run E1–E3 on the integrated stack** (`tests/load/run.sh`) and update `docs/results.md`. Add
  the catalogue phase of E2 (targets M1, M4) and E7 (availability age, target M7).
- **K7. Unauthorised-access experiment.** Script and write-up: read/cancel another user's hold, ticket and order
  (404), manager routes with a `user` token (403), another manager's event (404), friend data of another user.
  *Files:* `scripts/verify_access.sh`, `docs/`.
- **K8. Operations guide** in the README: scale a service (`--scale reservation-service=3`), diagnose a down
  service (health, logs in Grafana/Loki, DLQ), `down` vs `down -v`.

### Block 4 — final (together, short branches, one folder at a time)

- **D1. SAD update.** Mario: chapters on catalog, queue, reservation, deployment and experiments; mike: auth,
  profile, payment, security and the access experiment. Mark implemented vs planned.
- **D2. Translation to English.** Each person translates **their own folders** (table in §4). Shared files last,
  one at a time: `docs/` (except the SAD) Mario, `web-client` texts mike. `INICIO.md` is merged into the README.
- **D3. Presentation and demo script.** End-to-end journey, peak measurement, failure and recovery, access denial;
  each person presents their services and how they talk to the others.

## 6. Order at a glance

```
Block 1   M1 contracts ──────────────┐            K1 profile fixes
Block 2   M2 R14 ─ M5 prices         │            K2 refunds (needs M1)
          M3 ticket cancel ─ M4 ─ M8 │            K3 header ─ K4 profile/friends
          M6 totals/filters          │                     └─ K5 manager console (uses M2, M6)
          M7 client reads catalog (done)          K6 500-user seed
          M11 tokens (agree first) · M12–M16 │
Block 3   M9 upgrade/rollback · M10 E1–E3         K7 access experiment · K8 operations guide
Block 4   D1 SAD · D2 translation · D3 presentation (both)
```
