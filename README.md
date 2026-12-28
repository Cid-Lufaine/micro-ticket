# TicketGuard — concert ticketing with a virtual queue

Microservices platform for selling concert tickets with an anti-resale policy: a virtual queue absorbs the
opening rush, seats are held and paid all-or-nothing, and every service owns its data.
Course project *Resource Reservation Platform* (`docs/enunciado-proyecto-01.pdf`); the architecture is in
`docs/SAD-v1.5.pdf` (markdown copy: `docs/SAD.md`).

> **Status: unified version.** The queue/sale section (queue, reservation, payment, psp-sim, auth) is joined with
> the group's catalog-service and profile-service. What changed while joining them, and why, is in
> [`docs/inventario-integracion.md`](docs/inventario-integracion.md). What is done and what is left, split between the two of us: [`docs/work-plan.md`](docs/work-plan.md). Part of the documentation and code comments
> are still in Spanish and will be translated.

## Services

| Service | Responsibility | Store | Origin |
|---|---|---|---|
| `catalog-service` (×2) | Cities, venues and seat layouts, events, prices; availability read view | catalog-db, redis-cache | Group branch `feat/catalog-service` |
| `profile-service` | Personal data, friends, friend requests | profile-db | Group branch `p4-services` |
| `auth-service` | Accounts, passwords (Argon2id), RS256 tokens, JWKS | auth-db | Queue/sale section |
| `queue-service` (×2) | Virtual queue and admission passes | redis-queue (AOF) | Queue/sale section |
| `reservation-service` (×2, event stack) | Seats, holds, orders, tickets | reservation-db | Queue/sale section |
| `payment-service` | Simulated charges and refunds, idempotent | payment-db | Queue/sale section |
| `psp-sim` | Payment gateway simulator with injectable faults | memory | Queue/sale section |

Only reservation → payment (and payment → psp-sim) is synchronous. Everything else travels through RabbitMQ
(`ticketguard.events`, versioned JSON envelopes, transactional outbox, idempotent consumers, retries 1 s/5 s/30 s
and a DLQ). Contracts: `contracts/openapi/ticketguard-v1.yaml` and `contracts/events/*.json`.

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
referencia-grupo/     group material still to be ported (profile/friends/operator screens, 500-user seed)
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

- **Windows:** `iniciar.cmd` does it on its first run (step 4).
- **Linux, Mac or Git Bash:** `bash deploy/make-env.sh`

### 4. Build and start every container

- **Windows:** double-click **`iniciar.cmd`**. It starts Docker Desktop if needed, creates `.env`, builds the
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
| platform | traefik, api-gateway ×2, web-client, problem, socket-proxy · catalog-service ×2, catalog-db, redis-cache · profile-service, profile-db · auth-service, auth-db · queue-service ×2, redis-queue · payment-service, payment-db, psp-sim · rabbitmq · prometheus, grafana, loki, promtail, logs-socket-proxy · one-shot: `*-migrate`, seeder, profile-demo-seed |
| event | event-gateway, reservation-service ×2, reservation-db, problem, socket-proxy · one-shot: reservation-migrate |

Each database runs its migrations in its own `*-migrate` container before its service starts; catalog's also loads
the reference data (3 cities × 3 venues: theater, auditorium and stadium).

### 5. Check it is up

```bash
docker compose --env-file .env -f deploy/platform/compose.yaml ps     # every service "healthy"
docker compose --env-file .env -f deploy/event/compose.yaml ps
curl -k https://localhost/v1/events                                    # the three demo events
bash scripts/verify_h0.sh                                              # both stacks and the broker
```

| What | URL |
|---|---|
| Web store | <https://localhost> (self-signed certificate: accept it once) |
| Public API | <https://localhost/v1/...> (see the OpenAPI) |
| Grafana | <http://127.0.0.1:3000> (read-only, no password) |

### 6. Test data

The seeder goes through the real services: accounts in auth-service, names in profile-service, and events created
and published by the manager in catalog-service, which sends `event.published` to queue and reservation. The
friendships are written by profile-service itself (`profile-demo-seed`, demo only) dated 30 days ago, because R4
only lets friends of at least 24 h before the sale be chosen. **Every account uses the password `TicketGuard2026`.**

| Account | Notes |
|---|---|
| `ana@`, `bruno@`, `carla@`, `diego@`, `elena@`, `fabian@ticketguard.test` | Group 1: all friends with each other |
| `gabriela@`, `hugo@`, `irene@`, `javier@`, `karla@`, `luis@ticketguard.test` | Group 2: all friends with each other |
| `gerente@ticketguard.test` | `manager` role: owns the events and can administer them (`/v1/manager/events`) |
| `sinverificar@ticketguard.test` | Unverified: cannot join a queue (R2) |

| Event | Genre | City | Venue | Sale |
|---|---|---|---|---|
| Rock Night | rock | Monterrey | Citibanamex Auditorium (fan, ~1,900 seats) | already open |
| Indie Festival | indie | Mexico City | Mexico City Arena (stadium, ~5,400 seats) | opens 3 min after start-up |
| Symphony Orchestra | classical | Guadalajara | Diana Theater (900 seats) | opens 2 h after start-up |

About 20 % of each venue starts as taken (`blocked_seats`). The queue opens 15 min before the sale. Quick test
event, created in catalog in the city's theater: `bash scripts/nuevo-evento.sh <queue_in_sec> <sale_in_sec> [CDMX|MTY|GDL]`.
The seeder also writes `scripts/out/demo/demo.json` (accounts, friends, events) for the verifiers and e2e tests;
the web client does not use it.
No emails are sent: the password-reset link is written to the auth-service log. The PSP approves 70 % of charges;
`bash scripts/run.sh psp --approval-rate 1` approves everything, `--reset` restores it.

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
| Stop (keeps the data) | `detener.cmd` | `bash deploy/down.sh` |
| Start again | `iniciar.cmd` | `bash deploy/up.sh` |
| **Delete every account, purchase and event** and start from scratch | `reiniciar-datos.cmd` | `bash deploy/reset-data.sh` |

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
- **Ports 80/443 busy**: set `EDGE_HTTP_PORT` and `EDGE_HTTPS_PORT` in `.env` and start again.
- **A service is not healthy**: `docker logs ticketguard-platform-<service>-1`; Grafana → Logs shows every service.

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
purchase); `bash scripts/verify_rules.sh` checks cancellations, prices and sales totals in under a minute. Load: `bash tests/load/run.sh <scenario>`.
