# TicketGuard — guide for Claude Code

Concert ticket sales platform with an anti-scalping policy, divided into microservices.
It started with the section **sale of a ticket and virtual waiting queue** and now holds the whole platform.

## Reference documents (read before changing the design or the contracts)

- `docs/SAD-v1.5.pdf` (and its working version `docs/SAD.md`) — architecture document. It is the source of truth, except for what
  corrected by `docs/decisiones-fila-venta.md`.
- `docs/decisiones-fila-venta.md` — resolution of 6 contradictions of the SAD (outbox in Redis, cap by
  active passes, coordination of the pass with deadlines, `hold.created`, joining the queue again).
- `README.md` — start guide for whoever receives the project.
- `docs/work-plan.md` — current plan: tasks, owners (Mario / mike), folder ownership and order. Its
  status board (§1) says what is done: update the row when a task is merged. `docs/compliance-review.md` explains the findings. `docs/plan-venta-y-fila-virtual.md` is the closed plan of phases 0 to 6.

## Scope of this repository

**Unified final delivery** (repo `micro-ticket`, worked on by two people). Services: `catalog-service`,
`profile-service`, `auth-service`, `queue-service`, `reservation-service`, `payment-service`, `psp-sim`, plus
rabbitmq, redis-queue, redis-cache, one database per service and the Traefik gateways.
catalog-service publishes `event.published` / `event.status_changed`; profile-service publishes `friendship.*`.
The stubs in `scripts/` (catalog.py, profile) remain only to test the sale section in isolation and to generate
unsigned test JWTs for the load tests. Integration status and pending items: `docs/inventario-integracion.md`.

**Language.** The final application is in English: every new identifier, comment, log, message, test and doc is
written in English. Existing Spanish content is translated at the end, not piecemeal.

Messages and routes must follow `contracts/`. A change there is proposed and recorded in
`docs/decisiones-fila-venta.md` before it is applied.

## Architecture rules that are not negotiable

- Each service owns its data and has its own store. No service reads another one's database.
- The only synchronous call between services in the purchase path is reservation → payment (and payment → psp-sim);
  the public keys of auth-service are read in the background and cached (M11).
  Everything else travels through RabbitMQ (exchange `ticketguard.events`, topic, versioned JSON envelope).
- Producers with a transactional outbox (in queue-service: Redis Stream in the same Lua script).
  Idempotent consumers with `processed_messages`. Manual ack after the commit; retries at 1 s/5 s/30 s and a DLQ.
- Seats are assigned with a single `UPDATE ... WHERE status='FREE'` on the chosen seats,
  all or nothing, checking the affected rows (invariants I1–I5 of SAD 2.3).
- `Idempotency-Key` required in `POST /v1/holds`, checkout and `POST /internal/v1/payments`;
  it is checked BEFORE the admission pass.
- Errors in RFC 9457 format (`application/problem+json`) with a stable `code`.
- Another user's resource answers 404, not 403.

## Stack

Python 3.12 + FastAPI + Uvicorn · SQLAlchemy 2 + Alembic · PostgreSQL 16 · Redis 7 · RabbitMQ 3.13 ·
Traefik v3 · Docker Compose v2 (two projects: `deploy/platform` and `deploy/event`) ·
Prometheus/Grafana/Loki · pytest · Locust · web client in HTML+JS without a framework, served by nginx.

## Structure

```
contracts/openapi   OpenAPI 3.1 (ticketguard-v1.yaml)
contracts/events    JSON Schema of each message type
libs/ticketguard-common   shared library (JWT, errors, logs, metrics, outbox, consumer)
services/<service>  code, Dockerfile, migrations and tests of each service
deploy/platform     compose file of the platform stack (gateways, catalog, profile, auth, queue, payment...)
deploy/event        compose file of the event stack (event gateway, reservation x2, worker, reservation_db)
web-client          catalogue, queue, seat map, checkout, my tickets, profile, friends, manager
scripts             seed, demo seeder, catalog/profile stubs and milestone verifiers
tests/load          Locust scenarios (E1, E2, E3, E6)
tests/invariants    SQL query of the invariants
```

## Way of working

- Before each phase, review its section in the plan and propose the concrete steps.
- Each service must start with `docker compose up` and expose `/health/live` and `/health/ready`.
- Write tests together with the code; those of concurrency (last seat, retries) run
  against real PostgreSQL, not mocks.
- One branch per task, named after its id in `docs/work-plan.md` (e.g. `m2-catalog-actions`). When the task is
  done and its tests pass, Claude commits it (short imperative message in English), fetches `origin/main`, merges
  the branch into `main` with `--no-ff`, reruns the affected tests on `main`, pushes `main` and deletes the branch
  locally and on GitHub. A merge conflict with someone else's work (mike's) stops the process: Claude reports it
  and does not resolve it alone. Pull requests from others are reviewed and merged only when the user asks.
- Setup instructions for a fresh clone live in `README.md` ("Setting up a local test environment"): keep them
  true when adding services, ports or steps.
