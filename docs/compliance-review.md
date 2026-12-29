# Compliance review

Date: 2026-12-28, on commit `85d77a7`. Compares the repository with the course brief
(`docs/project-brief.pdf`) and the SAD (`docs/SAD.md`).

This file is a snapshot: it says what was found and how. **Whether each point is already fixed, and who owns it, is
in the status board of [`work-plan.md`](work-plan.md#1-status-board).**

**How it was checked.** Code reading, the seven test suites (309 tests, all passing), read-only queries to the
databases and requests to the running stacks. Not checked: the load tests were not repeated, and the CI runs on
GitHub were not looked at.

**Verdict.** The core (queue, hold, payment, ticket) works and keeps its invariants. The delivery does not meet every
requirement yet: refunds, part of event management, several screens and some mandatory experiments are missing.

## 1. What complies

| Area | Evidence |
|---|---|
| At least three business services, deployed separately | Six, each with its own store; only reservation → payment → psp-sim is synchronous |
| No overbooking, no repeated effects | Atomic `UPDATE`, idempotency keys; `tests/invariants/holds.sql` returns 0 rows on the running database; E1 and E3 in `results.md` |
| Uncertain payment | Reconciler; resolved in 117 s at most (limit 120 s) |
| Basic access control | `user` token on `/v1/manager` → 403; unknown ticket → 404; no token → 401; `/internal` not published |
| Operations | Health checks, automatic restart, metrics, logs, correlation id, retries and DLQ |
| Repository | Contracts, migrations, CI definition, README, example configuration without secrets |

## 2. Requirements not met

| # | Requirement | Finding | Task |
|---|---|---|---|
| G1 | R12, UC14: refund a cancelled ticket | payment-service does not consume `ticket.cancelled`. A ticket cancelled in the demo (refund 130000) still has its payment `SUCCEEDED` | K2 |
| G2 | R15, UC19: cancelling an event refunds every ticket | Holds are released, but sold tickets stay `ISSUED` | M4, K2 |
| G3 | R14, UC18: new prices are charged | `event.prices_changed` has no consumer. In one test event catalog says 99900 and reservation 90000 | M5 |
| G4 | UC20: sales totals per zone | `GET /v1/manager/events/{id}/sales` does not exist | M6 |
| G5 | UC01: filter by venue class and date | The parameters are ignored without an error | M6 |
| G6 | Manager, profile and friends screens; ticket cancel button | Do not exist | K3, K4, K5, M8 |
| G7 | Brief experiment: update and rollback (E5) | Not done; the repository has no version tag | M9 |
| G8 | Brief experiment: unauthorised access (E4) | Not written up | K7 |
| G9 | Performance targets M2, M3, M14, M16, M17 | Not met in `results.md`, measured before catalog and profile joined | M10, M16 |
| G10 | Targets M1, M4, M7 (catalogue latency and errors, availability age; E7) | Never measured | M10 |
| G11 | Operations guide; SAD matching what was built | Pending | K8, D1 |

## 3. Problems that were not in the plan

| # | Problem | Detail | Task |
|---|---|---|---|
| N1 | **Forged tokens are accepted** | Services read the user token without verifying its signature. A token with an invented signature read another account's profile and the manager's event list. SAD 4.5 accepts this for the demo, but E4 and target M11 ask for forged tokens to be rejected | M11 |
| N2 | **Refund messages are lost** | `ticket.cancelled` has no queue bound, so the broker drops it and the outbox marks it as published. Tickets cancelled before K2 will not be refunded on their own | K2 |
| N3 | Old availability is not flagged | `stale` is true only when there is no data; SAD S4 asks for it when `as_of` is older than 30 s. reservation publishes only on change, so it also needs a periodic refresh | M12 |
| N4 | R13 can be bypassed | `event_date` is not compared with `starts_at`: two events on the same day fit in one venue by sending another `event_date` | M13 |
| N5 | No per-IP rate limit at the edge | SAD 2.2 and 4.4 say it is implemented; only per-account limits exist | M14 |
| N6 | The public seat map has no seat states | `/v1/events/{id}/zones/{z}/seatmap` returns the layout only; the states need an account (`/v1/seat-map`). UC02 is for visitors | M12 |
| N7 | `GET /v1/manager/events` is not paginated | SAD 3.2 says it is | M13 |
| N8 | Friend request edge cases | A request to oneself, or accepting two crossed requests, would hit a database constraint (500). Found by reading, not reproduced | K1 |
| N9 | No lint in CI, no `pg_dump` backup | SAD 4.1 and 4.3 mention both | M15 |
| N10 | Smaller dataset than the SAD | Stadium 5,448 seats (SAD 20,000), 3 events (SAD 18). The 20,000-seat venue was added later, with 6 events | D1, M17 |
| N11 | Refund amount after a price change | A cancelled ticket refunds the seat's *current* price. Harmless today, wrong as soon as M5 changes prices of sold seats | M5 |

`GET /v1/friends?cursor=abc` answering 500 was confirmed too; it was already part of K1.
