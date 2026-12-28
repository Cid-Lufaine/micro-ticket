# Experiment 4 — Unauthorised Access & Resource Isolation

**Date:** 2026-12-28  
**Script:** [`scripts/verify_access.sh`](../scripts/verify_access.sh) (runs [`scripts/verify_access.py`](../scripts/verify_access.py) inside the `tools` container)  
**Target:** Both deployed stacks (`ticketguard-platform` + `ticketguard-event`), routed through `api-gateway` (`http://api-gateway:8080`) → `event-gateway` → microservices.

---

## 1. Objective & Security Rules Tested

Verify that TicketGuard enforces authentication, role-based access control (RBAC), resource ownership isolation, and network/gateway trust boundaries across every user-facing service (`auth`, `profile`, `catalog`, `queue`, `reservation`, `payment`):

1. **Authentication (`401 unauthorized`):** protected endpoints reject missing Bearer tokens with RFC 9457 `application/problem+json`.
2. **Anti-enumeration / Owner isolation (`404 not_found`):** accessing or mutating another user's hold, order, ticket, friend request, or another manager's event returns `404 not_found` (never `403`, so callers cannot probe whether a UUID belongs to someone else).
3. **Role enforcement (`403 forbidden`):** an ordinary `user` token cannot call `/v1/manager/*` administration routes.
4. **Rule R12 — Holder-only ticket cancellation (`403 not_ticket_holder`):** when user A pays for a gift ticket held by friend B, user A can view the ticket under `role=buyer` but cannot cancel it — only the holder (B) can cancel.
5. **Internal trust boundary (`404` at gateway):** internal routes (`/internal/v1/payments`, `/internal/v1/accounts`) are never routed by `api-gateway` and require signed HS256 service tokens (`aud` + `scope`) on the private `app` network.

---

## 2. Dataset & Reproducible Execution

### Prerequisites
Both stacks running and seeded (`bash deploy/up.sh`).

### Command
```bash
bash scripts/verify_access.sh
```

### Live Test Setup Created by the Script
- **Regular users:** `ana@ticketguard.test` and `bruno@ticketguard.test` (Group 1, mutual friends for 30 days via `profile-demo-seed`), `gabriela@ticketguard.test` (Group 2, unrelated third party), plus a disposable user `access-usr-<hex>@ticketguard.test`.
- **Managers:** `gerente@ticketguard.test` (Manager 1, creates and publishes a fresh theater event via `POST /v1/manager/events` and `POST /v1/manager/events/{id}/publish`) and an isolated `access-mgr-<hex>@ticketguard.test` (Manager 2).
- **Resources created:**
  - An active hold (`hold1`) owned by Ana (`Z1-R01-S01`).
  - A confirmed paid order (`order_id`) bought by Ana with two tickets: `ana_ticket` (`holder=Ana, payer=Ana`) and `bruno_ticket` (`holder=Bruno, payer=Ana`).
  - A pending friend request sent by Ana to the disposable user.
- `psp-sim` approval rate is temporarily set to `1.0` for deterministic checkout and restored to `0.7` in a `finally` block.

---

## 3. Expected vs. Observed Results (2026-12-28)

All **26 access-denial assertions** and **2 collection-isolation checks** passed with zero failures:

| Group | Attempted Unauthorised Action | Route | Expected | Observed | Result |
|---|---|---|---|---|---|
| **A. Unauthenticated** | Read profile without token | `GET /v1/profile/me` | `401 unauthorized` | `401 unauthorized` (`problem+json`) | PASS |
| **A. Unauthenticated** | Read friends without token | `GET /v1/friends` | `401 unauthorized` | `401 unauthorized` (`problem+json`) | PASS |
| **A. Unauthenticated** | Read tickets without token | `GET /v1/tickets?role=holder` | `401 unauthorized` | `401 unauthorized` (`problem+json`) | PASS |
| **A. Unauthenticated** | List manager events without token | `GET /v1/manager/events` | `401 unauthorized` | `401 unauthorized` (`problem+json`) | PASS |
| **B. Foreign Hold** | Gabriela reads Ana's active hold | `GET /v1/holds/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **B. Foreign Hold** | Gabriela cancels Ana's active hold | `DELETE /v1/holds/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **B. Foreign Hold** | Gabriela checks out Ana's hold | `POST /v1/holds/{id}/checkout` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **C. Foreign Order / Ticket** | Gabriela reads Ana's order | `GET /v1/orders/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **C. Foreign Order / Ticket** | Gabriela reads Ana's ticket | `GET /v1/tickets/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **C. Foreign Order / Ticket** | Gabriela lists own tickets | `GET /v1/tickets?role=holder` | Excludes Ana/Bruno | Isolated (`200`, none leaked) | PASS |
| **C. Foreign Order / Ticket** | Gabriela cancels Ana's ticket | `POST /v1/tickets/{id}/cancel` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **C. Rule R12 (Payer vs Holder)** | Ana (payer) cancels Bruno's gift ticket | `POST /v1/tickets/{id}/cancel` | `403 not_ticket_holder` | `403 not_ticket_holder` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana lists manager events | `GET /v1/manager/events` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana creates an event | `POST /v1/manager/events` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana reads a manager event | `GET /v1/manager/events/{id}` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana pauses an event | `POST /v1/manager/events/{id}/pause` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana edits event prices | `PATCH /v1/manager/events/{id}/prices` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **D. RBAC (`user` → Manager)** | Ana cancels an event | `POST /v1/manager/events/{id}/cancel` | `403 forbidden` | `403 forbidden` (`problem+json`) | PASS |
| **E. Foreign Manager Event** | Manager 2 lists own events | `GET /v1/manager/events` | Excludes Manager 1's | Isolated (`200`, none leaked) | PASS |
| **E. Foreign Manager Event** | Manager 2 reads Manager 1's event | `GET /v1/manager/events/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **E. Foreign Manager Event** | Manager 2 pauses Manager 1's event | `POST /v1/manager/events/{id}/pause` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **E. Foreign Manager Event** | Manager 2 edits Manager 1's prices | `PATCH /v1/manager/events/{id}/prices` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **E. Foreign Manager Event** | Manager 2 cancels Manager 1's event | `POST /v1/manager/events/{id}/cancel` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **F. Foreign Friend Data** | Ana (sender) accepts own request | `POST /v1/friends/requests/{id}:accept` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **F. Foreign Friend Data** | Gabriela accepts Ana's request to another user | `POST /v1/friends/requests/{id}:accept` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **F. Foreign Friend Data** | Gabriela deletes non-friend Bruno | `DELETE /v1/friends/{id}` | `404 not_found` | `404 not_found` (`problem+json`) | PASS |
| **G. Internal Boundary** | Call internal payment route via gateway | `POST /internal/v1/payments` | `404` | `404` (not routed) | PASS |
| **G. Internal Boundary** | Call internal account seed via gateway | `POST /internal/v1/accounts` | `404` | `404` (not routed) | PASS |

Post-attack integrity checks also confirmed that:
- Ana's active hold stayed `ACTIVE` after Gabriela's read/cancel/checkout attempts.
- Bruno's gifted ticket stayed `ISSUED` after Ana's and Gabriela's cancel attempts.
- Manager 1's event stayed `ON_SALE` after Manager 2's and Ana's mutation attempts.
- Ana's friendship with Bruno remained intact after Gabriela's `DELETE /v1/friends/{bruno_id}` attempt.

---

## 4. Security Analysis (Implemented vs. Planned)

- **Implemented:**
  - Asymmetric RS256 JWT signing with published JWKS (`/.well-known/jwks.json`) in `auth-service`, 15-minute access tokens, rotating 7-day refresh tokens (stored as SHA-256 hashes with reuse detection), and Argon2id password hashing.
  - Strict ownership checks scoped to `sub`/`user_id` from the JWT in every service, returning `404 not_found` on foreign resources to prevent UUID enumeration.
  - Role checks (`role == "manager"`) returning `403 forbidden` on `/v1/manager/*`, and holder-vs-payer separation (`403 not_ticket_holder`) on ticket cancellation (R12).
  - Signed HS256 service-to-service tokens (`aud`, `scope`, `exp`) for `/internal/v1/payments` and `/internal/v1/accounts`, plus gateway isolation so `/internal/*` is unreachable from outside.
  - Database-per-service isolation on private Docker networks with zero published database ports.
- **Demo trade-off / planned for production (SAD §4.5):**
  - Downstream services (`profile`, `catalog`, `queue`, `reservation`) currently read user JWT claims without verifying the RS256 signature locally so load tests can mint synthetic tokens (`scripts/token_stub.py`); `auth-service` always verifies its own RS256 signature. In a production deployment, signature verification against `auth-service`'s JWKS would be enabled in `ticketguard_common.auth.current_user` (or enforced centrally at `api-gateway`).
