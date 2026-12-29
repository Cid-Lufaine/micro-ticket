# Design — queue-service (Phase 1)

Principles: each transition is **one** Lua script that changes the state and writes to `q:outbox` (D2); the only clock is
Redis's `TIME`; nothing is stored twice if it can be derived (the counter of passes is `SCARD`).

## Keys (`q:<event>:`)

| Key | Type | Content |
|---|---|---|
| `meta` | hash | capacity, max_entries, rate, cap, sale_status, sale_at, opens_before, seq, tokens, tokens_at and dates of the last messages applied |
| `waiting` | zset | user → arrival sequence |
| `entry:<user>` | hash | current entry; lives 24 h after the final state |
| `admitted` | set | users with an active pass |
| `inactive` | zset | user → `inactive_expires_at + margin`; leaves with the first hold |
| `recent` | zset | admissions of the last second |
| `expired:<pass>` | string | pass expired by inactivity (24 h); identifies a late `hold.created` |

Global: `q:events`, `q:outbox`, `q:admission:lock`, `processed_messages:*`.

State of the queue, computed in each script (no timers): `CLOSED` before `sale_at − 15 min` or with CANCELLED/CLOSED;
`PAUSED`; `ADMITTING` with ON_SALE and `sale_at` reached; otherwise `OPEN`.

## Scripts (`services/queue-service/app/lua`)

| Script | Atomic effect |
|---|---|
| `join` | active entry → the same one; unknown; not open; full; added at the end; direct entry if nobody was waiting |
| `leave` | WAITING→LEFT; ADMITTED→DONE + `admission.ended (LEFT)`; repeatable |
| `published`, `status` | dedup; drop by `occurred_at` whatever is older than what was applied; CANCELLED/CLOSED are final |
| `hold` | dedup; D6; `created` of an expired pass → `late_hold_created_total`; `created` stops the inactivity timer; `closed` with PAID or 3 attempts → DONE + `admission.ended` |
| `tick` | checks and renews the lock; expires inactive users; empties an ended event in batches; admits |

`admit` (in `common.lua`, shared by `tick` and `join`):
`n = min(⌊tokens⌋, rate − admitted in the last second, cap − SCARD admitted)`, with `ZPOPMIN` (arrival order).

The `event_id` of each message is derived with SHA-1 from the pass and the type: a pass is granted and ended only once.

## Worker

Tick of 100 ms per event of `q:events`. Lock with a random token and a TTL of 3 s; `tick` itself checks the token, so a hung
worker that wakes up admits nobody. Even with two of them, the rate and the cap are checked inside the script.

## Accepted limits

- A late `hold.created` may leave more active holds than the cap (LIM-1); `late_hold_created_total` measures it.
- An earlier entry of the same user (D5) answers 404: only the current one is kept.
- Keys are derived inside the script: it needs a single Redis instance (ADR-03).
- A change of `ADMISSION_RATE_PER_SEC` or of the cap applies to an event when it receives another `event.published`.

## Check of H1

`bash scripts/run.sh verify-h1`: black box through api-gateway and RabbitMQ (does not read Redis).
