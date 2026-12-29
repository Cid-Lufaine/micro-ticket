# Experiment 5: update and rollback under load

Date: 2026-12-29. Covers the brief's update and rollback experiment, SAD 4.7 and target M13 (**0** 5xx during the change).
Command: `bash scripts/upgrade_rollback.sh [catalog-service|reservation-service]` (both stacks up; about 6 min each).

## 1. What is updated

| Version | Content |
|---|---|
| `v1.0.0` | Integrated platform; the instances announce that they are leaving (`/health/ready` → 503 while `/tmp/draining` exists) |
| `v1.0.1` | Catalogue queries no longer read the seat layout (cause of the failures of §4) |
| `v1.1.0` | `city_name` in `CatalogEvent`: an additive, optional field, with an additive migration (nullable column) in catalog-service |

The images are built from the git tags, not from the working folder. reservation-service has the same code in every version: its run
proves that changing its instances loses no hold or payment in progress, not a change of its code.

## 2. Procedure

1. Start the new instances **one at a time** next to the old ones (`--scale`, `--no-recreate`); the migration runs first.
2. When the new ones are ready, mark the old ones as draining. The gateway checks `/health/ready` and stops sending them traffic;
   they finish what they have in progress.
3. When Docker sees them unhealthy, stop and remove them.
4. Rollback: the same steps with the previous image. **The schema is not downgraded.**

Rules that make the rollback possible: migrations only add (nullable columns, new tables); a version accepts a schema newer than its
own (`migration_check` in `libs/ticketguard-common`); nothing is removed until no running version uses it. `v1.0.1` answered normally
on the schema of `v1.1.0`, and the values of `city_name` stay in the database for the next update.

**Load during the change:** 70 simulated users, about 113 requests/s: catalogue list, detail and availability, and complete
purchases (queue, hold, payment) on a class B event. The payment simulator approves everything, so every failure is ours. Afterwards the
script runs the invariants query (`tests/invariants/holds.sql`).

## 3. Results

catalog-service, `v1.0.1` → `v1.1.0` → `v1.0.1`, first of two runs:

| Phase | Seconds | Requests | 5xx or no answer | p50 ms | p95 ms | `city_name` in the answer |
|---|---|---|---|---|---|---|
| v1.0.1 | 20 | 2,284 | 0 | 101 | 188 | no 647 |
| updating to v1.1.0 | 43 | 4,854 | 0 | 105 | 278 | yes 839, no 627 |
| v1.1.0 | 20 | 2,326 | 0 | 99 | 204 | yes 701 |
| rolling back to v1.0.1 | 40 | 4,513 | 0 | 104 | 294 | yes 634, no 674 |
| v1.0.1 again | 20 | 2,308 | 0 | 101 | 217 | no 667 |

The second run gave the same result: 16,250 requests, 0 failures, p95 of 286 and 303 ms during the changes and 193–213 ms
outside them. In total, 836 purchases, all PAID; no hold lost; invariants kept.

reservation-service, `v1.0.0` → `v1.1.0` → `v1.0.0`, one run:

| Phase | Seconds | Requests | 5xx or no answer | p50 ms | p95 ms |
|---|---|---|---|---|---|
| v1.0.0 | 20 | 2,295 | 0 | 38 | 150 |
| updating to v1.1.0 | 44 | 4,553 | 0 | 147 | 888 |
| v1.1.0 | 20 | 2,185 | 0 | 56 | 588 |
| rolling back to v1.0.0 | 45 | 4,677 | 0 | 190 | 852 |
| v1.0.0 again | 20 | 2,244 | 0 | 62 | 473 |

446 purchases, all PAID; no hold lost; invariants kept. During the change both versions answer at the same time and the client accepts
both: that is the check of compatibility. The change is not free: this run was made with catalogue `v1.1.0` built before the fix of
`v1.0.1`, and its p95 went from 150 to almost 900 ms while instances started.

## 4. Runs that failed

Before these results, three runs of catalog-service from `v1.0.0` **did not meet** the target. They are the reason for the procedure of §2:

| Run | 5xx | Cause | Change |
|---|---|---|---|
| 1 | 95 of ~12,900 | The old containers were removed before the gateway stopped using them | Drain, and wait until they are seen as unhealthy |
| 2 | 1 of 14,254 | An old instance ran out of CPU while two new ones started | Start them one at a time |
| 3 | 2 of 15,957 | Same symptom. Every catalogue query read and decoded the whole seat layout (up to 370 KB of JSON per event) | `v1.0.1`: the layout is read only by the routes that return it |

`v1.0.0` was already published, so the fix has its own version instead of moving the tag. An update **from `v1.0.0`** can still lose
one or two requests in 15,000; from `v1.0.1` on, none in the runs made.

## 5. Limits

- One computer for the platform and the load generator; one level of load. Raw data in `tests/load/results/` (not in git).
- The gateways, brokers and databases are not updated without interruption: they have a single instance.
- A change that is not additive (renaming or removing a column, another meaning for a field) needs two releases.
