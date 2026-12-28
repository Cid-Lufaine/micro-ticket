# Project 01 — Resource Reservation Platform (Requirements Summary)

> Distilled from `Project_01_Microservices_Reservations.pdf` (UPPA Master's — Microservices course, groups of 3–5 students) and cross-referenced with TicketGuard's [`SAD.md`](SAD.md) for **Participant P4** (`auth-service`, `profile-service`, `payment-service`, `psp-sim`).

---

## 1. Objective & Functional Scope

Design, justify, implement, and evaluate a **microservices platform** for reserving limited-quantity resources (TicketGuard's chosen domain: **event tickets with named gifts to friends, anti-scalping rules, virtual queue, and simulated payment**).

- **Core functional flow:**
  - Users browse availability, request a reservation, receive an explicit outcome, and later retrieve its status.
  - Managers administer resources (confirmation, expiry, pause/resume, pricing, cancellation with refund).
  - External payments and emails may be **simulated**, provided contracts, error codes, and failure modes are explicit.
  - A **simple interface or demonstration client** (HTML/JS static client) is sufficient — *"The number of technologies and interface sophistication do not compensate for an unjustified architecture."*

### Mandatory Contextual Constraints
1. **Concentrated traffic peak:** opening reservations triggers a sharp influx; availability reads are much more frequent than confirmations.
2. **High contention & retries:** multiple users simultaneously request the last resource; lost responses cause clients to retry without creating duplicate business effects.
3. **Partial failure & graceful degradation:** a component becomes slow or unavailable during a reservation, while browsing must keep meeting its service level.

---

## 2. Architecture Justification & Contracts (Dossier Requirements)

- **Usage requirements & measurable targets:** actors, user journeys, delivered scope vs. planned extensions, normal/peak volumes, p95 latencies, error rates, and recovery times (distinguishing real-world targets from local demo thresholds).
- **Minimum decomposition:** at least 3 distinct business application services (databases, proxies, and brokers do not count).
- **Architecture Decision Records (ADRs):** every major choice must link **constraint → solution → alternative considered → accepted trade-off**.
  - Key P4 ADRs in `SAD.md`: **ADR-05** (Database per Service on private data networks) and **ADR-14** (Identity split: `auth-service` vs `profile-service` linked asynchronously by `user.registered`).
- **Required views:** Context, Service view (ownership + persistence), Deployment view (containers, networks, trust boundaries), and Sequence diagrams (happy path + >= 2 failure/degraded scenarios).
- **Complete API & message contracts:** OpenAPI/HTTP paths, schemas, validation, pagination, versioning, idempotency, error codes; plus broker producers, consumers, channels/routing keys, acknowledgements, deduplication, retries, and DLQs.
- **Mechanisms inventory:** routing/load balancing, health checks (liveness + readiness + restart policy), timeouts/retries/circuit breakers/observability, and auth/authz/secrets/encryption (explicitly separating **implemented** vs **planned**).

---

## 3. Implementation, Deployment & Operations Deliverables

- **Executable containerized system** with real network exchanges and persistence (local Docker Compose / VM is sufficient; paid cloud or Kubernetes not required).
- **Repository contents:** source code, pinned dependencies, `.env.example` (never real secrets), API contracts, DB migrations, deployment scripts, simulators/seed data, tests, and a **CI pipeline** (tests + artifact/image builds).
- **Operations guide:** clean-start commands, ports, test accounts, viewing logs/metrics, diagnosing an unavailable service, scaling instances, normal stop vs. destructive reset (`down` vs `down -v`).
- **Update & rollback test:** document and test upgrading one service between two versions and rolling back (downtime, in-flight work, API compatibility, DB migration rollback strategy).

---

## 4. Required Verification Experiments

Each experiment must include reproducible steps/scripts, dataset, load, expected vs. observed outcomes, and bottleneck analysis:

1. **Concurrent requests for the last resource** — verify no overbooking and idempotent retry behavior.
2. **Traffic peak** — compare normal vs. peak load, and 1 instance vs. multiple instances (including the load-distribution mechanism).
3. **Failure during a reservation** — stop a component mid-flow, observe client-visible state, recovery, and reconciliation of uncertain confirmations.
4. **Unauthorised access** — attempt viewing/cancelling another user's resource and calling manager operations with an ordinary `user` account.
5. **Update and rollback** — recorded execution between two tagged/identified versions.

---

## 5. P4-Specific Business Rules (from `SAD.md`)

- **Auth (`auth-service`):** Argon2id password hashing; 15-min access JWT (`sub`, `role`, `verified`, `exp`); 7-day rotating refresh token (stored as SHA-256); 1-h single-use password reset token (always `202` to prevent user enumeration); publishes `user.registered` via Transactional Outbox.
- **Profile & Friends (`profile-service`):**
  - Consumes `user.registered` idempotently (`processed_messages`) to create profile and link pending invitations.
  - **R4:** Max **50 friends per user** (enforced on both sender and receiver; 51st friend → `409 friend_limit_reached`); mutual acceptance; friendship must exist **>= 24 h** before sale opening (propagated via `friendship.created` with `since`).
  - **R5:** Friend request by email; if recipient has no account yet, invitation is saved with `recipient_id = NULL` and expires after **7 days** (always returns `202`).
  - Bidirectional uniqueness enforced at DB level (`user_a_id < user_b_id`).
- **Payment & PSP (`payment-service`, `psp-sim`):**
  - Internal API (`/internal/v1/...`) protected by `X-Service-Token`.
  - Idempotent charges by `idempotency_key` (`201` new / `200` replay; `503` on PSP timeout); publishes `payment.completed` via Outbox.
  - Idempotent partial/full refunds per `ticket_id` (HTTP + async consumer for `ticket.cancelled`).

---

## 6. Presentation & Assessment Criteria

- Present context, architectural decisions + trade-offs, a complete end-to-end user journey, load measurements, failure + recovery, and an access-denial demonstration.
- **Every group member must be able to explain their contribution and interactions with other services.**
- Graded on: context-to-architecture fit, contract precision, implementation quality, reproducible deployment/updates, evidence of security/resilience/performance, and demonstration clarity.
