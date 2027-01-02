# TicketGuard — concert ticketing with a virtual queue

Microservices platform for selling concert tickets with an anti-resale policy: a virtual queue absorbs the
opening rush, seats are held and paid all-or-nothing, and every service owns its data.
Course project *Resource Reservation Platform* (`docs/project-brief.pdf`); the architecture is in
`docs/SAD-v1.5.pdf` (markdown copy: `docs/SAD.md`).

> **Status: unified version.** The queue/sale section (queue, reservation, payment, psp-sim, auth) is joined with
> the group's catalog-service and profile-service. What changed while joining them, and why, is in
> [`docs/integration-inventory.md`](docs/integration-inventory.md). What is done and what is left, split between the two of us: [`docs/work-plan.md`](docs/work-plan.md).

## Services

| Service | Responsibility | Store | Origin |
|---|---|---|---|
| `catalog-service` (×2) | Cities, venues and seat layouts, events, prices; availability read view | catalog-db, redis-cache | Group branch `feat/catalog-service` |
| `profile-service` | Personal data, friends, friend requests | profile-db | Group branch `p4-services` |
| `auth-service` | Accounts, passwords (Argon2id), RS256 tokens, JWKS | auth-db | Queue/sale section |
| `queue-service` (×2) | Virtual queue and admission passes | redis-queue (AOF) | Queue/sale section |
| `reservation-service` (×2, event stack) | Seats, holds, orders, tickets | reservation-db | Queue/sale section |
| `payment-service` (×3) | Simulated charges and refunds, idempotent | payment-db | Queue/sale section |
| `psp-sim` | Payment gateway simulator with injectable faults | memory | Queue/sale section |

Only reservation → payment (and payment → psp-sim) is synchronous. Everything else travels through RabbitMQ
(`ticketguard.events`, versioned JSON envelopes, transactional outbox, idempotent consumers, retries 1 s/5 s/30 s
and a DLQ). Contracts: `contracts/openapi/ticketguard-v1.yaml` and `contracts/events/*.json`.

What each step of a purchase uses, and how many instances answer (explained in `docs/SAD.md` §2.4):

![Navigation flow and instances](docs/platform-flow.svg)

## Repository layout

```
contracts/            OpenAPI 3.1 and the JSON Schema of every message
libs/ticketguard-common   shared library: app factory, errors, JWT, logs, metrics, outbox, consumer
services/<service>/   code, Dockerfile, migrations and tests of each service
deploy/platform/      Compose stack "platform": gateways, platform services, databases, broker, observability
deploy/event/         Compose stack "event": event gateway, reservation ×2, reservation-db
web-client/           browser client (HTML + JS, served by nginx)
scripts/              seeder, stubs (catalog/profile, to test the sale alone), milestone verifiers
tests/load/           Locust scenarios · tests/e2e: real-browser tests · tests/invariants: SQL checks
.github/workflows/    CI: every test suite, then every image
```

## Setting up a local test environment

### 1. Requirements

- **Docker Desktop** (Windows/Mac) or **Docker Engine 24+ with Compose v2** (Linux). Nothing else: services,
  tests and tools run in containers. Python is not needed on the host.
- At least 4 vCPU and 8 GB of RAM for the Docker VM (8 vCPU / 16 GB for the load experiments).
- Free ports **80** and **443** (change `EDGE_HTTP_PORT` / `EDGE_HTTPS_PORT` in `.env` otherwise) and **3000** on
  127.0.0.1 for Grafana (`GRAFANA_PORT`).

### 2. Get the code

```bash
git clone https://github.com/Cid-Lufaine/micro-ticket.git
cd micro-ticket
```

### 3. Configure

`.env` holds the passwords; it is never committed. It is created from `.env.example`, replacing every `change-me`
with a random value:

- **Windows:** `start.cmd` does it on its first run (step 4).
- **Linux, Mac or Git Bash:** `bash deploy/make-env.sh`

### 4. Build and start every container

- **Windows:** double-click **`start.cmd`**. It starts Docker Desktop if needed, creates `.env`, builds the
  images, starts both stacks, waits for the test data and opens <https://localhost>.
- **Linux, Mac or Git Bash:**

  ```bash
  bash deploy/up.sh        # creates the shared network, builds and starts "platform" then "event"
  docker logs -f ticketguard-platform-seeder-1     # test data (about 1 min on the first run)
  ```

The first run takes several minutes (it builds every image). `up.sh` waits until every container is healthy.
It creates:

| Stack | Containers |
|---|---|
| platform | traefik, api-gateway ×2, web-client, problem, socket-proxy · catalog-service ×2, catalog-db, redis-cache · profile-service, profile-db · auth-service, auth-db · queue-service ×2, redis-queue · payment-service ×3, payment-db, psp-sim · rabbitmq · prometheus, grafana, loki, promtail, logs-socket-proxy · one-shot: `*-migrate`, seeder, profile-demo-seed |
| event | event-gateway, reservation-service ×2 (API), reservation-worker (background work), reservation-db, problem, socket-proxy · one-shot: reservation-migrate |

Each database runs its migrations in its own `*-migrate` container before its service starts; catalog's also loads
the reference data (3 cities × 4 venues: theater, auditorium, stadium and grand stadium).

### 5. Check it is up

```bash
docker compose --env-file .env -f deploy/platform/compose.yaml ps     # every service "healthy"
docker compose --env-file .env -f deploy/event/compose.yaml ps
curl -k https://localhost/v1/events                                    # the demo events
bash scripts/verify_h0.sh                                              # both stacks and the broker
```

| What | URL |
|---|---|
| Web store | <https://localhost> (self-signed certificate: accept it once, or see below) |
| Public API | <https://localhost/v1/...> (see the OpenAPI) |
| Grafana | <http://127.0.0.1:3000> (read-only, no password) |

**Optional: remove the browser warning.** `deploy/tls-setup.sh` creates a local certificate authority and a certificate for `localhost` in
`deploy/platform/certs/` (not committed: it holds private keys). It needs `openssl`, which Git Bash includes.

```bash
bash deploy/tls-setup.sh
docker restart ticketguard-platform-traefik-1
```

The browser trusts it once `ca.crt` is trusted by the system. On Windows, from PowerShell:
`certutil -user -addstore Root deploy\platform\certs\ca.crt`; the script prints the command for this computer. Whoever has `ca.key` could
then imitate any site on this computer: do not share it, and remove the authority when you finish
(`certutil -user -delstore Root "TicketGuard Local Dev CA"`).

### 6. Test data

The seeder goes through the real services: accounts in auth-service, names in profile-service, and events created
and published by the manager in catalog-service, which sends `event.published` to queue and reservation. The
friendships are written by profile-service itself (`profile-demo-seed`, demo only) dated 30 days ago, because R4
only lets friends of at least 24 h before the sale be chosen. **Every account uses the password `TicketGuard2026`.**
An account you register yourself needs 10 characters or more, with an uppercase letter, a number and a special character.

| Account | Notes |
|---|---|
| `ana@`, `bruno@`, `carla@`, `diego@`, `elena@`, `fabian@ticketguard.test` | Group 1: all friends with each other |
| `gabriela@`, `hugo@`, `irene@`, `javier@`, `karla@`, `luis@ticketguard.test` | Group 2: all friends with each other |
| `manager@ticketguard.test` | `manager` role: owns the events and can administer them (`/v1/manager/events`) |
| `queen@`, `daft.punk@ticketguard.test` and other bands | `artist` role: offer their own concerts. Like the manager, they cannot buy or have friends |
| `unverified@ticketguard.test` | Unverified: cannot join a queue (R2) |

| Event | Genre | City | Venue | Sale |
|---|---|---|---|---|
| Rock Night | rock | Monterrey | Citibanamex Auditorium (fan, ~1,900 seats) | already open |
| Indie Festival | indie | Mexico City | Mexico City Arena (stadium, ~5,400 seats) | opens 3 min after start-up |
| Symphony Orchestra | classical | Guadalajara | Diana Theater (900 seats) | opens 2 h after start-up |
| World Tour | pop | Mexico City | Mexico City Stadium (grand stadium, 20,000 seats) | already open |
| Northern Rock Fest | rock | Monterrey | Monterrey Stadium (20,000 seats) | opens 1 h after start-up |
| Latin Legends | latin | Guadalajara | Guadalajara Stadium (20,000 seats) | opens 24 h after start-up |

Part of each venue starts as taken (`blocked_seats`): almost all of the zones next to the stage and of the cheapest
ones, and little of the rest, so that the occupancy map shows the whole gradient. The queue opens 15 min before the sale. Quick test
event, created in catalog in the city's theater: `bash scripts/new-event.sh <queue_in_sec> <sale_in_sec> [CDMX|MTY|GDL]`.
One more event with seats taken, in any type of venue:
`bash scripts/run.sh seeder event --shape grand_stadium --occupied --opens-in 60 --city CDMX`.
The seeder also writes `scripts/out/demo/demo.json` (accounts, friends, events) for the verifiers and e2e tests;
the web client does not use it.
No emails are sent: the password-reset link is written to the auth-service log
(`docker logs ticketguard-platform-auth-service-1 2>&1 | grep reset.html`). The PSP approves 80 % of charges;
`bash scripts/run.sh psp --approval-rate 1` approves everything, `--reset` restores it.

**Famous people.** The start also creates famous users and artist managers up to 500 accounts (`SEED_USERS=500`), among them the quick
accounts of the login page (Checo Pérez, Lionel Messi, Queen...). Some of their friendships are only 4 hours old, so those friends
appear as "friends for less than 24 h" in the seat map and cannot receive a ticket (rule R4).

**Concerts of the artists.** With the six events of the table there are 18 on start: the other 12 belong to artist accounts (Queen, Daft Punk,
Coldplay...) and are already on sale, with part of their seats taken.

**More people and sold tickets (optional).** With the platform running, from the root of the repository (on Windows, from
Git Bash and with `py` instead of `python3`):

```bash
python3 scripts/seed_famous_db.py        # up to 1,135 accounts instead of 500
python3 scripts/seed_events_tickets.py   # sells 56 tickets of the artists' concerts (about 1 min)
```

They do not depend on each other. Both can be repeated; a data reset deletes what they create. An event created by hand in the manager console always starts empty.

**Demo of the queue.** `bash scripts/demo.sh` creates *Evento Demo* with 60 people in the queue that moves slowly, to use Ana, Bruno and Carla by
hand: [`docs/presentation.md`](docs/presentation.md) §3b.

**First purchase.** Open <https://localhost>, log in as `ana@ticketguard.test`, choose *Rock Night*, join the queue (with few
people the turn comes in seconds), choose up to 6 adjacent seats and a friend for each extra one, press *Hold & Pay* and then *Pay now* (the card is
simulated and nothing typed is sent, but it has to be complete: for example `4532 1234 5678 9012`, any future date and CVV `123`). The ticket
is in *My tickets*. To try several accounts at once use one browser tab for each: the session belongs to the tab.

### Inspecting the data (development only)

Each service owns a PostgreSQL database on a private network with no published port. To browse them:

- **Windows:** double-click `db-viewer.cmd`. **Git Bash / Linux:** `bash deploy/dev-tools/up.sh`.
- It starts Adminer on <http://127.0.0.1:8081> (`DB_VIEWER_PORT` in `.env`) and prints one login link per database
  with its password (from `.env`). Stop it with `bash deploy/dev-tools/down.sh`.
- It is a test tool, not part of the architecture: it is the only container joined to every data network, so never
  start it outside a local machine.
- From a terminal instead: `docker exec -it ticketguard-platform-catalog-db-1 psql -U catalog -d catalog`
  (same pattern for `auth`, `profile`, `payment`; reservation is `ticketguard-event-reservation-db-1`).

Tables, columns and relations of every database: [`docs/data-model.md`](docs/data-model.md), generated from the
running databases by `bash scripts/data-model.sh` (run it again after a migration).

### 7. Stop, restart, reset

| | Windows | Linux / Git Bash |
|---|---|---|
| Stop (keeps the data) | `stop.cmd` | `bash deploy/down.sh` |
| Start again | `start.cmd` | `bash deploy/up.sh` |
| **Delete every account, purchase and event** and start from scratch | `reset-data.cmd` | `bash deploy/reset-data.sh` |

### 8. Back up and restore

From Git Bash or Linux, with the platform running:

```bash
bash deploy/backup.sh                        # the five databases, in backups/<UTC date>; keeps the last 7
bash deploy/restore.sh --check backups/<date>   # tests a backup in a temporary PostgreSQL; changes nothing
bash deploy/restore.sh backups/<date>        # REPLACES all current data and starts both stacks
```

- To survive losing the computer, write to another disk: `BACKUP_DIR=/mnt/external bash deploy/backup.sh`. For a daily
  copy, run that command from cron or the Windows Task Scheduler.
- On a new machine: clone, create `.env` (step 3) and run `deploy/restore.sh`; it also builds and starts everything.
- The virtual queue is not in the backup: buyers who were waiting must join again. Events, friendships and tickets
  sold reach queue-service again on their own.
- The files hold accounts and the token signing key, unencrypted: keep them private.

### 9. Troubleshooting

- **The seeder stops with "Accounts exist but demo.json is missing"**: data from another run (or from an older copy
  of the project, which uses the same volume names) is still there. Reset the data (step 7).
- **A route answers `404 page not found` (plain text)** after editing `deploy/platform/api-gateway/routes.yaml`:
  on Windows, Traefik does not see changes to mounted files. `docker restart ticketguard-platform-api-gateway-1
  ticketguard-platform-api-gateway-2`, then check `docker logs ticketguard-platform-api-gateway-1` for rule errors.
- **After updating without resetting the data, a new kind of message does not reach a service** (for example, whoever cancels all their tickets
  still cannot queue again): RabbitMQ only reads `deploy/platform/rabbitmq/definitions.json` when it starts.
  `docker restart ticketguard-platform-rabbitmq-1`.
- **Ports 80/443 busy**: set `EDGE_HTTP_PORT` and `EDGE_HTTPS_PORT` in `.env` and start again; the shop is then at
  `https://localhost:<port>`.
- **PostgreSQL refuses the password after changing `.env`**: a database keeps the password it was created with. Put the old
  one back or reset the data (step 7).
- **`$'\r': command not found` in a `.sh`**: an editor saved it with Windows line endings. `sed -i 's/\r$//' <file>.sh`.
- **A service is not healthy**: `docker logs ticketguard-platform-<service>-1`; Grafana → Logs shows every service.

## Operations guide

### 1. Scaling service instances

Stateless services sit behind Traefik (`api-gateway` or `event-gateway`), which discovers new replicas automatically
through `socket-proxy` and load-balances across them with no configuration change:

```bash
# Scale reservation-service in the event stack (default: 2)
docker compose --env-file .env -f deploy/event/compose.yaml up -d --scale reservation-service=3 --no-recreate

# Scale platform services (e.g. catalog-service or queue-service; default: 2)
docker compose --env-file .env -f deploy/platform/compose.yaml up -d --scale catalog-service=3 --no-recreate

# Verify active replicas and health
docker compose --env-file .env -f deploy/event/compose.yaml ps
```

- All database-backed workers (`SqlOutboxRelay`, `payment-service` resolver, `reservation-service` expiry/reconcile)
  use `FOR UPDATE SKIP LOCKED`, so extra replicas do not duplicate work.
- Leave `auth-service` at 1 replica (its sliding-window login rate limits are in memory, SAD 2.4).
- Running `bash deploy/up.sh` restores the default replica counts defined in `compose.yaml`.

### 2. Diagnosing a down or degraded service

Follow this sequence when a route returns `503 service_unavailable`, latency spikes, or events stop flowing:

1. **Check container state and health checks (`/health/live` vs `/health/ready`):**
   ```bash
   docker compose --env-file .env -f deploy/platform/compose.yaml ps
   docker compose --env-file .env -f deploy/event/compose.yaml ps
   # Last health-check output of an unhealthy container
   docker inspect --format '{{json .State.Health}}' ticketguard-event-reservation-service-1
   ```
   `/health/live` reports process liveness; `/health/ready` verifies database connectivity and that Alembic migrations
   are at head (brokers are deliberately excluded from readiness per SAD 4.3 so an unavailable RabbitMQ does not kill
   synchronous reads).

2. **Inspect centralized logs and metrics in Grafana (<http://127.0.0.1:3000>):**
   - **Logs (Loki / Promtail):** open the **Logs** dashboard (`deploy/platform/grafana/dashboards/logs.json`) and
     filter by container/service or search by the `request_id` returned in every RFC 9457 error response (which
     propagates across services and RabbitMQ envelopes as `correlation_id`).
   - **Metrics (Prometheus):** open **Sale opening** (`opening.json`) to inspect p95 latency per route, 4xx/5xx
     rates, admission rate, outbox lag, and DLQ depth.
   - Quick CLI tail for a single container:
     ```bash
     docker logs --tail 100 -f ticketguard-platform-payment-service-1
     ```

3. **Check RabbitMQ queues, active consumers, and Dead-Letter Queues (DLQ):**
   ```bash
   docker compose --env-file .env -f deploy/platform/compose.yaml exec rabbitmq \
     rabbitmqctl list_queues name messages consumers
   ```
   - Every main queue (`<service>.events`) should show `consumers >= 1`. If `consumers` is `0`, restart the affected
     service.
   - Messages that fail transient processing retry automatically through `.retry.1s` → `.retry.5s` → `.retry.30s`;
     permanent or exhausted failures land in `<service>.events.dlq` (e.g. `reservation-service.events.dlq`,
     `profile-service.events.dlq`, `payment-service.events.dlq`).
   - Inspect a dead-lettered message without removing it:
     ```bash
     docker compose --env-file .env -f deploy/platform/compose.yaml exec rabbitmq \
       rabbitmqadmin get queue=reservation-service.events.dlq ackmode=ack_requeue_true count=5
     ```

4. **Recover a stopped or crashed service:**
   ```bash
   docker compose --env-file .env -f deploy/event/compose.yaml up -d --wait reservation-service
   # or restart a platform service:
   docker compose --env-file .env -f deploy/platform/compose.yaml restart profile-service
   ```
   Traefik stops routing to unhealthy replicas within a few seconds and resumes traffic once `/health/ready` passes.

### 3. Updating a service and rolling back

`bash scripts/upgrade_rollback.sh catalog-service` (or `reservation-service`) goes from one tagged version to the next and back
with traffic running, and fails if a request gets a 5xx or an invariant breaks. The version of each service is
`CATALOG_VERSION` / `RESERVATION_VERSION` in `.env`. Procedure, rules for migrations and results:
[`docs/experiment-5-upgrade.md`](docs/experiment-5-upgrade.md).

### 4. Normal stop (`down`) vs. destructive reset (`down -v`)

| Operation | Command | Effect on data (volumes) | When to use |
|---|---|---|---|
| **Normal stop** | `bash deploy/down.sh` (runs `docker compose ... down` on `event` then `platform`) | **Preserves all named volumes** (`auth_db`, `profile_db`, `catalog_db`, `payment_db`, `reservation_db`, `redis_queue` AOF, `rabbitmq_data`). | Stopping your machine or pausing work; `bash deploy/up.sh` resumes with all existing accounts, events, and tickets intact. |
| **Destructive reset** | `bash deploy/reset-data.sh` (runs `docker compose ... down -v` on both stacks, then `up.sh`) | **Permanently deletes all volumes** and re-runs migrations + `seeder` + `profile-demo-seed` from scratch. | Starting a clean demo, resetting expired demo dates, or after changing database passwords in `.env` (PostgreSQL only applies `POSTGRES_PASSWORD` on initial volume creation). |

> **Warning:** Never run `docker compose ... down -v` if you want to keep existing accounts, events, holds, or
> orders — the `-v` flag immediately removes every database volume in that stack.

## Tests

CI also runs the linter (`ruff.toml`, and shellcheck for the scripts); the local command is in `ruff.toml`.

Each suite runs against real databases in containers (the same commands run in CI):

```bash
docker compose -f services/<service>/compose.test.yaml run --rm --build tests
docker compose -f services/<service>/compose.test.yaml down -v
```

`<service>`: `auth-service`, `catalog-service`, `profile-service`, `queue-service`, `reservation-service`,
`payment-service`; the shared library, the contracts and the broker topology: `libs/ticketguard-common/compose.test.yaml`.

Milestones (both stacks up): `bash scripts/verify_h0.sh` … `verify_h6.sh` (H6: real browser from sign-up to
purchase); `bash scripts/verify_rules.sh` checks cancellations, prices and sales totals in under a minute; `bash scripts/verify_sold_out.sh`, the end of
the queue when the last ticket is sold (about 2 min). Load: `bash tests/load/run.sh <scenario>`.
