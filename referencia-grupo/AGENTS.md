# AGENTS.md — Context & Guide for AI Assistants (`P4-microservices`)

Read this file first when entering this repository. It summarizes the architecture, current state, conventions, operational gotchas, and pending work for **Participant P4** of the **TicketGuard Event Ticketing Platform** (UPPA Master's — *Services and MicroServices*).

---

## 1. Project Overview & Ownership

This repository implements the **P4 platform services** of TicketGuard (see [`docs/SAD.md`](docs/SAD.md) for the full Software Architecture Document and [`docs/PROJECT_REQUIREMENTS.md`](docs/PROJECT_REQUIREMENTS.md) for the distilled course requirements from the project PDF):

| Service | Responsibility | Container Port | Local Host Port* | Database (PostgreSQL 16) | Private DB Network |
|---|---|---:|---:|---|---|
| `auth-service` | Registration, login, Argon2id hashing, JWT issuing (15 min), rotating refresh tokens (7 d), password reset/change | `8000` | `8001` | `auth_db` | `auth-data` (`internal: true`) |
| `profile-service` | Personal profile (`name`, `phone`, `city`), friend requests, bidirectional friendships, cursor pagination | `8000` | `8002` | `profile_db` | `profile-data` (`internal: true`) |
| `payment-service` | Internal payment charges (`/internal/v1/...`), idempotent refunds (HTTP + async), PSP integration | `8000` | `8003` | `payment_db` | `payment-data` (`internal: true`) |
| `psp-sim` | External payment gateway simulator (`POST /psp/charges`, 70% approval rate, 100–500 ms delay) | `8000` | `8004` | — (stateless) | — |

\* Host ports `8001–8004` are used when exposed locally; in full platform mode services are reached through the shared Traefik API Gateway and external Docker networks `app` (P1/P2/P3/RabbitMQ) and `link` (P3 `reservation-service` ↔ `payment-service`). RabbitMQ runs on `5672` (AMQP) and `15672` (Management UI, `guest`/`guest`).

---

## 2. Tech Stack & Architectural Patterns

- **Runtime & Framework:** Python `3.12-slim`, FastAPI `0.115`, Uvicorn, Pydantic v2 (`pydantic-settings`, `email-validator`).
- **Persistence:** PostgreSQL 16, SQLAlchemy `2.0` async + `asyncpg`, Alembic migrations (auto-executed in each service's `Dockerfile` CMD: `alembic upgrade head && uvicorn ...`).
- **Security:** `passlib[argon2]` (**Argon2id**; `auth-service` has a `384M` memory limit vs `256M` for others per **ADR-14**), `python-jose[cryptography]` (JWT), SHA-256 hashing for opaque refresh/reset tokens.
- **Messaging:** RabbitMQ (`ticketguard.events` durable **topic** exchange) via `aio-pika`.
- **Database per Service (ADR-05):** 3 separate Postgres containers on `internal: true` networks; **zero cross-database foreign keys**.
- **Transactional Outbox:** Every state change that emits an event writes to `outbox` in the **same ACID transaction**. `outbox_relay.py` polls every `200 ms` using `SELECT ... WHERE published_at IS NULL ORDER BY created_at LIMIT 50 FOR UPDATE SKIP LOCKED` (backed by partial index `ix_outbox_unpublished`) and publishes persistent messages (`DeliveryMode.PERSISTENT`).
- **Idempotent Consumers + DLQ:** Consumers check `processed_messages(event_id PK)` inside the transaction and route exceptions to `<queue>.dlq`.
- **Error Format:** RFC 7807 Problem Details via `_problem(...)` helper in routers.
- **Observability:** Every DB-backed service exposes `GET /health/live` and `GET /health/ready` (`SELECT 1`).

---

## 3. Event Contracts (RabbitMQ)

Exchange: `ticketguard.events` (`topic`, durable).

| Event / Routing Key | Producer | Consumer Queue | Purpose |
|---|---|---|---|
| `user.registered` | `auth-service` | `profile-service.user.registered` | Auto-creates `profiles` row and links pending R5 friend requests matching `recipient_email` |
| `friendship.created` | `profile-service` | *(P3 `reservation-service`)* | Propagates `(user_id, friend_id, since)` so R4 (>= 24 h) can be validated locally |
| `friendship.removed` | `profile-service` | *(P3 `reservation-service`)* | Removes cached friendship projection |
| `payment.completed` | `payment-service` | *(P3 `reservation-service`)* | Notifies `SUCCEEDED` or `FAILED` + `failure_code` |
| `ticket.cancelled` | *(P3 `reservation-service`)* | `payment-service.ticket.cancelled` | Triggers idempotent refund per `ticket_id` |

---

## 4. Database Schemas & Invariants

- **`auth_db`** (`auth-service/app/models/account.py`):
  - `accounts(user_id PK, email UNIQUE, password_hash, role, is_verified, created_at, updated_at)`
  - `refresh_tokens(token_id PK, user_id FK CASCADE, token_hash UNIQUE, expires_at, revoked_at, created_at)` — rotated on `/v1/auth/refresh`.
  - `password_reset_tokens(token_id PK, user_id FK CASCADE, token_hash UNIQUE, used_at, expires_at, created_at)` — 1 h TTL, single-use (`410 Gone` if reused/expired).
  - `outbox(event_id PK, type, routing_key, payload JSONB, created_at, published_at)` + partial index `ix_outbox_unpublished`.
- **`profile_db`** (`profile-service/app/models/profile.py`):
  - `profiles(user_id PK, email UNIQUE, name, phone, city, created_at, updated_at)`
  - `friend_requests(request_id PK, sender_id FK CASCADE, recipient_email, recipient_id FK SET NULL nullable, status, expires_at, created_at)` — supports **R5** (invite by email even before recipient registers; 7-day TTL; always returns `202`).
  - `friendships(friendship_id PK, user_a_id FK CASCADE, user_b_id FK CASCADE, since)` — enforces bidirectional uniqueness via `CheckConstraint("user_a_id < user_b_id")` + `UniqueConstraint("user_a_id", "user_b_id")`, and **R4** max 50 friends on both sides (`409 friend_limit_reached`).
  - `outbox` + `processed_messages(event_id PK, processed_at)`.
- **`payment_db`** (`payment-service/app/models/__init__.py`):
  - `payments(payment_id PK, order_id, idempotency_key UNIQUE, payer_id, amount_minor, currency, status, failure_code, psp_charge_id, created_at, updated_at)` — idempotent `POST /internal/v1/payments` (`201` new / `200` replay; `503` on PSP timeout).
  - `refunds(refund_id PK, payment_id FK CASCADE, ticket_id UNIQUE, amount_minor, reason, status, created_at)` — idempotent per `ticket_id`; supports partial refunds and flips payment to `REFUNDED` once cumulative refunded amount reaches `amount_minor`.
  - `outbox` + `processed_messages`.

---

## 5. Intentional Demo vs. Production Simplifications (SAD §4.5)

Do **not** "fix" these as bugs unless explicitly asked to harden for production:
- **JWT signing:** Demo uses `HS256` with `JWT_SECRET_KEY`; `/.well-known/jwks.json` returns `{"keys": []}`. Production target is `RS256` + JWKS.
- **`profile-service` JWT validation:** `dependencies.py` intentionally sets `verify_signature: False` (checks `exp` only) per SAD §4.5 simulated accounts.
- **`payment-service` internal auth:** `X-Service-Token` accepts any non-empty header value in demo (production target: service JWT with `aud=payment-service`, `scope=payments:write`).
- **Emails:** Password reset links and R5 friend invitations are written to container logs instead of SMTP.
- **CORS:** None of the FastAPI apps currently register `CORSMiddleware`. Any browser frontend needs either a reverse proxy/nginx BFF or explicit CORS middleware.

---

## 6. Useful Commands (Local Dev, Seed & Tests)

```bash
# Start stack (requires external networks `app` and `link`)
./scripts/deploy.sh

# Seed ~500 realistic users, ~3,660 friendships, requests, payments & refunds
# (Pure Python 3 stdlib; password for all seeded users: TicketGuard2026!)
# Showcase accounts: alice@ticketguard.com (49 friends — 1 away from R4 limit!),
# bob@ticketguard.com, charlie@ticketguard.com, diana@ticketguard.com, manager@ticketguard.com
python3 scripts/seed.py --users 500

# Check RabbitMQ queues & active consumers (should show consumers=1 on both main queues)
docker exec rabbitmq rabbitmqctl list_queues name messages consumers

# Run service tests locally (requires reachable Postgres matching *_DB_URL)
cd auth-service && pytest tests/ -v
cd profile-service && pytest tests/ -v
cd payment-service && pytest tests/ -v
cd psp-sim && pytest tests/ -v
```

### Known Operational Gotcha
- After host sleep/resume (macOS / Docker Desktop), `aio_pika`'s `queue.iterator()` task in `profile-service` and `payment-service` can silently stop (`consumers = 0` in `rabbitmqctl list_queues`). Durable queues preserve all messages without loss; restarting `profile-service` and `payment-service` immediately reconnects and drains them.

---

## 7. Current Status & Pending Work

### Done
- [x] Full backend implementation for `auth-service`, `profile-service`, `payment-service`, `psp-sim`.
- [x] Alembic migrations (`0001_initial.py`) for `auth_db`, `profile_db`, `payment_db`.
- [x] Transactional Outbox relay + RabbitMQ topic exchange consumers + DLQs.
- [x] Pytest async test suites for all 4 services + GitHub Actions CI (`.github/workflows/ci.yml`).
- [x] Deployment script (`scripts/deploy.sh`) and 500-user hybrid seed script (`scripts/seed.py`).
- [x] Course requirements summary (`docs/PROJECT_REQUIREMENTS.md`) distilled from the project PDF.
- [x] Minimal static HTML/JS frontend (`web-client/`) with local CORS-free proxy (`python3 web-client/server.py --port 8080`), White & Blue light theme + Dark Mode toggle:
  - Visitor access screen: Login (`UC05`), Register with password confirmation (`UC03`), Password reset & confirm (`UC04`), auto-routing by JWT `role`.
  - **User portal (`role: "user"`):** Friends management (`UC06`, R4 `X/50` + `>= 24 h`, R5 invites, pending accept `:accept` with sender name & email, delete), Profile & password security (`UC23`), and Checkout + Tickets (`UC10`, `UC11`, `UC13`, `UC14` — assigns eligible `>= 24 h` friends, real `payment-service` + `psp-sim` charges via server-side P3 facade keeping `X-Service-Token` off the browser, `PAID`/`402`/`202 PAYMENT_UNCERTAIN` + reconciliation + R12 ticket refund).
  - **Manager portal (`role: "manager"`):** Events management layout (`UC16–UC20`, R13–R15 ready for P2/P3), Manager Profile (`UC23`), and password security (no friends section per `UC06`).
  - **Local Operator Console (`/operator.html`, SAD §1.2):** live health of all 4 services + RabbitMQ queues + DB counts, internal `payment-service` charge/idempotency (`201`→`200`)/`401` no-token/reconciliation/HTTP & RabbitMQ `ticket.cancelled` refund tests, and recent `payment_db` table.

### Missing / Next Steps
- [ ] **P2/P3 integration & future Manager analytics (`web-client/`):** Connect Manager Events (`catalog-service` P2 + `reservation-service` P3), replace temporary checkout facade with real P3 `reservation-service`, optional future Manager user/growth graph visualization, and `nginx:1.27` Dockerfile per SAD §4.2.
- [ ] **Consumer auto-recovery:** Wrap `run_consumer()` in `profile-service/app/messaging/consumer.py` and `payment-service/app/messaging/consumer.py` with a retry/backoff loop so consumers recover automatically if RabbitMQ drops or restarts.
- [ ] **Full-platform integration testing:** Validate end-to-end flows with P1/P2/P3 stacks (Traefik gateway routes, `reservation-service` over `link` network, `ticket.cancelled` & `friendship.*` events).
- [ ] **Repo housekeeping:** Clean up duplicate untracked PDF copies at repo root (already archived in `docs/`); commit `scripts/seed.py` and `AGENTS.md` when ready; never commit `.env`.

---

## 8. Guidelines for AI Assistants Editing This Repo

1. **Never commit `.env`** or hardcode real credentials.
2. **Preserve microservice boundaries:** never query another service's database from inside a microservice. Any global visualization tool (`web-client` debug endpoint or scripts) must stay strictly outside service codebases.
3. **Keep CI green:** do not break `pytest tests/ -v` or Docker builds in `.github/workflows/ci.yml`.
4. **Respect SAD invariants:** keep `R4` (<= 50 friends, `user_a_id < user_b_id`), `R5` (always `202` on invite/reset), payment/refund idempotency, and RFC 7807 error envelopes intact.
5. **English only in the repo:** all code, UI copy, comments, commits, and documentation in this repository must be written in English.
