# TicketGuard — guía para Claude Code

Plataforma de venta de tickets para conciertos con política anti-reventa, dividida en microservicios.
Este repositorio desarrolla la sección de **venta de un ticket y fila virtual de espera**.

## Documentos de referencia (leer antes de cambiar diseño o contratos)

- `docs/SAD-v1.5.pdf` — documento de arquitectura completo. Es la fuente de verdad, salvo lo que
  corrige `docs/decisiones-fila-venta.md`.
- `docs/decisiones-fila-venta.md` — resolución de 6 contradicciones del SAD (outbox en Redis, tope por
  pases activos, coordinación del pase con fechas límite, `hold.created`, reingreso a la fila).
- `INICIO.md` — guía de arranque para quien recibe el proyecto.
- `docs/work-plan.md` — current plan: tasks, owners (Mario / mike), folder ownership and order. Its
  status board (§1) says what is done: update the row when a task is merged. `docs/compliance-review.md` explains the findings. `docs/plan-venta-y-fila-virtual.md` is the closed plan of phases 0 to 6.

## Alcance de este repositorio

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

## Reglas de arquitectura que no se negocian

- Cada servicio es dueño de sus datos y tiene su propio almacén. Ningún servicio lee la base de otro.
- La única llamada síncrona entre servicios es reservation → payment (y payment → psp-sim).
  Todo lo demás viaja por RabbitMQ (exchange `ticketguard.events`, topic, sobre JSON versionado).
- Productores con outbox transaccional (en queue-service: Redis Stream en el mismo script Lua).
  Consumidores idempotentes con `processed_messages`. Ack manual tras el commit; reintentos 1 s/5 s/30 s y DLQ.
- La asignación de asientos es un único `UPDATE ... WHERE status='FREE'` sobre los asientos elegidos,
  todo o nada, verificando las filas afectadas (invariantes I1–I5 del SAD 2.3).
- `Idempotency-Key` obligatoria en `POST /v1/holds`, checkout y `POST /internal/v1/payments`;
  se comprueba ANTES que el pase de admisión.
- Errores en formato RFC 9457 (`application/problem+json`) con `code` estable.
- Un recurso ajeno responde 404, no 403.

## Stack

Python 3.12 + FastAPI + Uvicorn · SQLAlchemy 2 + Alembic · PostgreSQL 16 · Redis 7 · RabbitMQ 3.13 ·
Traefik v3 · Docker Compose v2 (dos proyectos: `deploy/platform` y `deploy/event`) ·
Prometheus/Grafana/Loki · pytest · Locust · cliente web en HTML+JS sin framework servido por nginx.

## Estructura

```
contracts/openapi   OpenAPI 3.1 (ticketguard-v1.yaml, solo las rutas de esta sección)
contracts/events    JSON Schema de cada tipo de mensaje
libs/ticketguard-common   librería compartida (JWT, errores, logs, métricas, outbox, consumidor)
services/<servicio> código, Dockerfile, migraciones y pruebas de cada servicio
deploy/platform     compose del stack platform (gateways, queue, payment, psp-sim, rabbitmq...)
deploy/event        compose del stack event (event gateway, reservation x2, reservation_db)
web-client          pantallas de espera, mapa de asientos, checkout, mis tickets
scripts             seed, seeder de la demo, stubs de catalog/profile y verificadores de hitos
tests/load          escenarios Locust (E1, E2, E3, E6)
tests/invariants    consulta SQL de invariantes
```

## Forma de trabajar

- Antes de cada fase, revisar su sección en el plan y proponer los pasos concretos.
- Cada servicio debe arrancar con `docker compose up` y exponer `/health/live` y `/health/ready`.
- Escribir pruebas junto con el código; las de concurrencia (último asiento, reintentos) se hacen
  contra PostgreSQL real, no con mocks.
- One branch per task, named after its id in `docs/work-plan.md` (e.g. `m2-catalog-actions`). When the task is
  done and its tests pass, Claude commits it (short imperative message in English), fetches `origin/main`, merges
  the branch into `main` with `--no-ff`, reruns the affected tests on `main`, pushes `main` and deletes the branch
  locally and on GitHub. A merge conflict with someone else's work (mike's) stops the process: Claude reports it
  and does not resolve it alone. Pull requests from others are reviewed and merged only when the user asks.
- Setup instructions for a fresh clone live in `README.md` ("Setting up a local test environment"): keep them
  true when adding services, ports or steps.
