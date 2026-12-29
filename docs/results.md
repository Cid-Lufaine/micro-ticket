# Results of Phase 5 — Validation and experiments

Report of the ticket sale and virtual queue section against targets M2, M3, M5, M6, M8, M12 and M14–M17 of SAD 1.6, with
experiments E1, E2 (queue and hold phases), E3 (a, b, d) and E6 of SAD 6. The thresholds are those of the SAD (M2 with the
demo value, see below); none was adjusted after measuring.

## 1. Environment

| | |
|---|---|
| Machine | One laptop: Intel Core i7-11800H, 8 physical cores, 16 logical CPUs; 64 GB of RAM, 31 GiB assigned to Docker |
| Software | Windows 11, Docker Desktop (WSL 2, kernel 6.18), Docker Engine 29.8.2, Compose v5.5.1 |
| Images | Own services 0.1.0 (built on 2026-12-02); postgres 16, redis 7, rabbitmq 3.13, traefik v3.7, nginx 1.28 (digests pinned in the compose files) |
| Generator | Locust on the same machine (container `load`, quota of 4 CPUs and 2 GB), not on a second machine as SAD 6 asks |
| Final configuration | 2 queue-service replicas (IMP-32), gateways at 512 MB (IMP-33), 2 of reservation-service except in the ×1 variants, admission at 50/s with a cap of 1,000 active passes, 600 s holds (30 s in E6) |
| Data | Seed of 5,000 accounts; event of class B (5,000 seats) or C (1,000), new in each run; redis-queue with its own volume, emptied before each run (LIM-6) |
| Power | Machine plugged in during every valid run |

Measurements are taken at the entry point (Traefik), without Internet latency. With the generator on the same machine, its
CPUs compete with the services: in E2 the VM uses about 10 of the 16 logical CPUs.

Valid runs: those in `tests/load/results/` from `20261203-103117` on (those in `descartadas/`, discarded, and `diag/` do not
count). Three full rounds of E2, E3 b, E3 d and E6, and ten repetitions of E1. Full table: `bash tests/load/run.sh` leaves
`summary.json` in each folder and `python tests/load/aggregate.py` (inside the `load` image) gives median [min–max]. The
results are not versioned (`tests/load/results/` is in `.gitignore`); the aggregated table is in
`docs/results-phase-5-data.txt`.

## 2. Summary

| Target | Demo goal | Result (median [min–max]) | Met? |
|---|---|---|---|
| **M2** p95 of `POST /v1/holds`, 409 included | ≤ 600 ms with up to 50 admitted holds/s | 398 ms [200–1,183] at the lowest level (72 requests/s, 44 created/s); 2.2–3.8 s in the others | **No** |
| **M3** p95 of checkout with simulated payment | ≤ 3 s at 25 payments/s | 1.1 s [0.7–2.2] at 21 payments/s; 3.1–4.4 s at 14–18 payments/s with more load | **Not at 25/s** (yes at 21/s) |
| **M5** overselling | 0 | 0 invariant violations in every run | **Yes** |
| **M6** duplicated effect with the same key | 0 | 0 (E1 c: 40 accounts × 5 simultaneous attempts, ×10; E1 d: double payments; E3 b: 1,800 repetitions) | **Yes** |
| **M8** seats free after expiring | ≤ 15 s | max. 5.1 s (300 of 300) | **Yes** |
| **M12** uncertain payment resolved | ≤ 120 s, never a success before PAID | EXPIRED_UNPAID after 117.1 s; late success refunded; never PAID without payment | **Yes** |
| **M14** p95 of joining and polling | ≤ 200 ms at ~1,000 polls/s | ≤ 144 ms up to ~550 polls/s; at ~700/s, 1 of 3 runs above; at ~1,250 offered, 6–8 s | **Not at 1,000/s** |
| **M15** admission control | 0 violations; "queue full" ≤ 200 ms | 0 violations; queue full p95 13–22 ms | **Yes** |
| **M16** 5xx in hold and checkout | < 1 % | 0 % [0–4.4] at the lowest level; 14–26 % with more load; 3.0 % [1.0–7.9] in E1 e | **No** |
| **M17** sell-out | sold = capacity, nothing HELD after expiring | 100 % only in 1 of 10 repetitions; median 974 of 1,000 [944–1,000]; 0 HELD at the end in all 10 | **No** |

Highest sustained level measured (3 of 3 runs within the goal): the queue alone meets M14 up to about 550 polls/s; the
purchase does not meet M2 in all three runs at any level. The best point is 290 polls/s with 50 admissions/s (reservation ×2
with cap): M2 in 2 of 3, M3 in 3 of 3 at 21 payments/s, M16 in 2 of 3.

## 3. Results by experiment

### 3.1 E2 — opening peak (queue and holds)

Class B. `USERS` = n: n × 10 accounts waiting, polling as `poll_after` says; the admitted ones ask for 0.6 seats already
taken for each free one (80 holds/s offered with 50 admissions/s) and half of them pay. Ramp of 120 s; analysis window
120–180 s (`-u75` to `-u450`) or 135–250 s (`full`, 10,000 waiting). 3 runs per level.

| Variant | Polls/s | Hold (200/201/409) /s | M2 p95 (ms) | Payments/s | M3 p95 (ms) | Join p95 | Poll p95 | M16 % |
|---|---|---|---|---|---|---|---|---|
| ×2, cap, u75 | 290 | 72 | 398 [200–1,183] | 21 | 1,119 [693–2,239] | 12 | 10 | 0.0 [0–4.4] |
| ×2, cap, u150 | 400 | 62 | 2,236 [327–3,645] | 17 | 3,144 [903–4,275] | 17 | 14 | 14.7 [0–15.3] |
| ×2, cap, u300 | 547 | 63 | 2,614 [1,230–4,626] | 18 | 3,755 [2,736–4,884] | 40 [34–144] | 29 [22–100] | 14.3 [4.3–23.3] |
| ×2, cap, u450 | 698 | 54 | 3,797 [2,742–3,845] | 16 | 4,354 [3,902–4,413] | 154 [143–344] | 101 [94–221] | 25.9 [17.6–26.4] |
| ×2, cap, full | 1,253 (offered) | 17 | 606 [581–720] | 5 | 933 [884–1,172] | 8,112 | 6,603 | 0.4 [0–2.2] |
| ×1, cap, u75 | 290 | 35 | 1,741 [1,724–1,869] | 10 | 3,247 [3,241–3,288] | 8 | 7 | 32.1 [30.7–32.9] |
| ×1, cap, full | 1,276 (offered) | 13 | 831 [687–1,342] | 4 | 1,571 [1,387–1,827] | 10,014 | 6,407 | 0.4 [0–7.6] |
| ×2, no cap (80/s), u75 | 321 | 0.6 | 7,229 [1,352–8,925] | 0.2 | 4,329 [2,975–6,404] | 28 | 23 | 29.8 [29.3–36.6] |
| ×2, no cap (80/s), full | 743 | 6 | 23,785 [13,290–41,390] | 2 | 6,521 [6,076–7,257] | 10,650 | 19,800 | 26.1 [22.7–31.4] |

"Hold /s" counts only 200, 201 and 409 (what M2 measures); the 403 `admission_not_ready` and the 503 are apart.

**M2, not met.** Only the lowest level stays within in 2 of 3 runs. From 400 polls/s on, the p95 goes above 2 s even though
the admission stays at 50/s. Each reservation-service process is at 103–106 % of a core at every level with cap (u75 and
u450), while the VM uses 6 to 11 of the 16 CPUs: the limit is the CPU of one Python process per instance, which serves the
API and also the consumers, the outbox relay, the sweeper and the reconciler. With more load in the queue the 403
`admission_not_ready` grow (3,040 in a u450 run): the client receives the pass before reservation consumes
`admission.granted`, because the consumer shares that saturated core. reservation_db is not the bottleneck (≤ 1 core). With a
single instance the p95 triples; without the cap, up to 8,500 active passes are let in and the hold degrades completely (p95
from 7 to 41 s), as the SAD foresees for the variant without cap.

In `full` the p95 (606 ms) is low because few holds arrive (17/s): the queue is degraded (see M14) and few admitted users get
to hold. It does not prove M2.

**M14, not met at 1,000 polls/s.** With 2 queue-service replicas (IMP-32) joining and polling stay below 200 ms up to ~550
polls/s in the 3 runs; at ~700/s one run gives 344 and 221 ms. With 10,000 waiting (1,250 polls/s offered) the p95 is 6 to
10 s, there are 503 and tens of thousands of `404 page not found` (LIM-7) after Traefik's restarts: the kernel kills it because
of memory (1 or 2 restarts per `full` run, 3 without cap) and the api-gateways reach their 512 MB limit (IMP-33). The
queue-service replicas are at 84–96 % of a core.

**M3, not proven at 25 payments/s.** The generator reaches 21 payments/s at level u75 (half of the holds created) with a p95 of
0.7 to 2.2 s. At the levels with more load the p95 goes above 3 s at 16–18 payments/s, because of the same saturation of
reservation.

**M16, not met under load.** The 5xx of hold and pay are 503 for `lock_timeout` or an exhausted pool, and connections cut when
reservation is saturated. Only the lowest level with two instances stays at 0 % (2 of 3 runs).

### 3.2 E2 — full queue (class C, sale not open)

200 new accounts per second for 60 s: exactly 3,000 entries (3 × capacity) and from number 3,001 on, `503 queue_full`. p95 of
the `queue_full` answer: 13.3, 14.7 and 21.7 ms; of every request, 15.4 ms [15.3–23.4]. **M15 is met.**

### 3.3 E1 — last seats (10 repetitions)

Class B for a–c, class C for e. Every account goes through the queue (admission at 50/s) before the burst. The seed of each
repetition is fixed (`REP`). Invariants queried after each run: **0 violations in all 40**.

| Scenario | Result in the 10 repetitions | Expected (SAD 6) |
|---|---|---|
| a: 200 accounts, the same block of 6 | exactly one 201 and 199 × 409 in each; 6 sold (0 if the winner's payment is declined: 3 of 10) | a single 201 |
| b: 200 random blocks of 1–6 on 10 seats | from 4 to 10 holds created, from 1 to 10 sold; no seat with two owners | no overlaps, ≤ 10 sold |
| c: 40 accounts × 5 simultaneous attempts with the same key | one hold per account (40 of 40) (the 5 answers 201 of each account carry the same hold) | 1 reservation per user |
| d: the winners pay twice at once with the same key | always the same final state in both answers; a single charge per order (213,698 charges, 213,698 orders in payment_db at the end) | 0 duplicated charges |
| e: 1,500 buyers for 1,000 seats | sold: 988, 979, 1,000, 985, 969, 957, 951, 944, 956, 981; no seat HELD at the end; admission ≤ 50/s and ≤ 1,000 active | 100 % sold, nothing HELD |

M5, M6 and M15 are met. **M17 is not:** only repetition 3 sells 100 %. In E1 e reservation is saturated (hold p95 1.5 s
[1.0–2.3], M16 3.0 % [1.0–7.9], pay p95 3.5 s): from 9 to 811 payments per repetition end in 503 (repetition 3, the only one
that sells out, had 9). Those holds stay alive until they expire and their seats give 409 to the others; the generator's
buyers give up after 60 attempts (484 to 549 leave per repetition), and when the seats are freed there is no demand left. The
part "nothing HELD after expiring" is met in all 10. The generator was not changed to force the sell-out.

**Burst of 200 simultaneous holds (extra data of E1, not M2).** p95 of `POST /v1/holds` with the 200 requests released at once:
749 ms [686–826] in a, 681 ms [652–954] in b; 573 ms [466–673] in c (200 requests of 40 accounts). It is an instant burst, not
the sustained rate of 50 admitted/s that defines M2.

### 3.4 E3 b and d — failure during the holds

600 admitted accounts hold at 15/s and repeat with the same key on any error; at the same time new accounts arrive at the
queue. After 10 s of load, `kill -9`; after 15 s, `docker start`. 3 runs of each.

- **b (one reservation instance):** 5xx only between 0.3 and 1.3 s after the `kill` (16 to 19 requests, 1.2 % [1.0–1.5] of the
  holds; LIM-4). The 600 repetitions return the same hold in the 3 runs: M6. The other instance keeps serving; the recovery is
  far below the 30 s of M9.
- **d (both queue-service instances):** nobody can join from 0.4 s to about 22 s after the `kill` (103 to 107 `503`, about 6 s
  after `docker start`). The holds of those who already had a pass go on without errors. It is the result the SAD expects
  ("nobody can join, browsing goes on").

### 3.5 E3 a — uncertain payment (M12)

`bash scripts/verify_h3.sh` on 2026-12-07 with the final configuration (black box through api-gateway, with the real 120 s; a
single run, because each takes about 3.5 min and is not a load test):

- slow psp-sim (8 s and 140 s): `202 PAYMENT_UNCERTAIN` in 1.1–1.2 s; the client goes on with `GET /v1/orders/{id}`.
- The success that arrives in time gives PAID after 7.7 s; with no answer, the order becomes EXPIRED_UNPAID after 117.1 s (limit
  120 s), the seat is freed without counting an attempt and the late success is refunded (REFUNDED). No ticket issued and no
  PAID shown without a confirmed payment (I5).
- payment-service stopped: 16 × `202 PAYMENT_UNCERTAIN` with a p95 of 4.2 s; then the breaker opens in both instances (503
  `payment_unavailable` in 8 ms), the holds stay ACTIVE, the 16 charges that never existed become PAYMENT_FAILED without
  counting an attempt and, when payment returns, the probe closes the breaker and the hold is paid.

**M12 is met.**

### 3.6 E6 — 30 s hold and three declined payments

100 accounts hold with `HOLD_DURATION_SEC=30` without paying; another account asks for the same seat before and after it
expires. Before: 409 in all 100. After: the seat is free in 3.8 s (median) and 5.1 s at most (M8, ≤ 15 s), and 100 of 100 are
held. Then, with psp-sim at 0 % approval, the third declined payment ends the pass (`403 attempts_exhausted` in the next
attempt, `admission.ended` with `ATTEMPTS_EXHAUSTED`) and the account enters again at the end of the queue with a new entry
(202). The same in the 3 runs. **M8 is met.**

## 4. Limitations

- **Generator on the same machine.** With a quota of 4 CPUs it competes with the services; in `full` it reaches 195 % of a core.
  SAD 6 plans a second machine. It was not measured with the generator outside.
- **Measurements on two dates.** Round 3 of E2 was resumed on 2026-12-03 at 15:47 after the machine was switched off (its first
  run, u75, is from 12:29), and E1 was cut by another shutdown in e-9: e-9 and repetition 10 were made on 2026-12-07 with the
  same images and configuration, after restarting the stacks. The cut e-9 is in `descartadas/`.
- **Few repetitions.** Three per level in E2, E3 and E6 (the minimum asked for): the ranges are wide (M2 u75 from 200 to 1,183
  ms) and the median of three is not a fine estimator.
- **Queue under full load.** With 10,000 waiting Traefik restarts because of memory (IMP-33) and leaves `404 page not found` in
  open connections (LIM-7); so `full` cannot be used to measure M2 or M14 with the load the SAD asks for.
- **No catalogue.** M1, M4 and the catalogue phase of E2 were not measured in this round.
- **M3 at 25 payments/s** was not reached: the payment rate depends on the holds created, which do not reach 50/s.

## 5. Proposed optimisations

None was applied in the measurements of sections 2 and 3. Points 1 to 4 were applied later in M16 (section 5.1).

1. **`reservation-worker` container.** Each reservation-service instance ran in a single process the API, the RabbitMQ consumer,
   the outbox relay, the expiry sweeper, the availability publisher and the three loops of the reconciler (`app/main.py`). With
   that process at 100 % of a CPU, messages are late (403 `admission_not_ready`) and requests wait. Moving them to their own
   container (one replica, with the lock the tasks already have) leaves the API's core only for HTTP and allows scaling the API
   without multiplying the loops.
2. **Remove the pool's previous ping.** `make_engine` used `pool_pre_ping=True` (`libs/ticketguard-common/.../db.py`): an extra
   `SELECT 1` per transaction. On a local network with its own PostgreSQL, `pool_recycle` and the error handling that already
   returns 503 are enough.
3. **Fewer statements in `POST /v1/holds`** (`app/holds.py`), without touching the `UPDATE ... WHERE status='FREE'` of I1 nor the
   order of the validations: a hold took 16 round trips to the database (BEGIN, ping, key, pass, attempts, sale, seats, friends,
   reservation, `claims`, the UPDATE, `reservation_seats`, availability, outbox, stored answer and COMMIT). The query of the sale
   can be joined with that of the seats; the reservation with `claims` in one statement with a CTE that returns how many
   beneficiaries went in; and `reservation_seats`, `availability_changes` and the outbox in another. With point 2, 11 are left.
   The query of attempts must stay apart from that of the pass: after waiting for its lock a new snapshot is needed.
4. **Retry in api-gateway of the idempotent GETs of the queue** (Traefik's `retry` middleware, 1 or 2 attempts, only
   `GET /v1/queues/...`): covers the loss of a queue-service replica without the client noticing. Not applied to POST or DELETE.

### 5.1 Applied in M16 (2026-12-29)

Points 1 to 4 are applied: `reservation-worker`, no pool ping in the API, one statement for the sale and the seats, one
for the reservation and its claims, and one for the seats, the availability note and the outbox message; and a retry of
`GET /v1/queues/...` (it covers a dropped connection, not the 404 of LIM-7). Sections 2 and 3 describe the version before.

E2, class B, 2 instances, window 120–180 s, on the integrated stack (catalog and profile included). **One run per
level**: enough to see the change, not to declare the targets met. That is M10, with three runs per level.

| | u75 before | u75 after | u150 before | u150 after |
|---|---|---|---|---|
| Polls/s | 289 | 289 | 399 | 398 |
| M2: p95 of `POST /v1/holds` (ms) | 1,588 | **78** | 3,181 | **225** |
| Holds created/s | 41.6 | 48.5 | 30.2 | 48.3 |
| M3: p95 of checkout (ms), payments/s | 2,812 at 21.1 | **183** at 24.3 | 4,081 at 16.1 | **740** at 24.2 |
| M16: 5xx in holds and checkout | 6.6 % | **0 %** | 12.7 % | **0 %** |
| 403 `admission_not_ready` | 1,602 | 0 | 3,395 | 0 |
| CPU of each reservation API / worker (% of a core) | 105 / – | 71 / 58 | 103 / – | 79 / 65 |

No invariant was broken. Polling p95 at u150 went from 23 to 64 ms (target: 200).

**Loss of the worker** (`docker kill` for 40 s): the API instances stay healthy; new admissions, expiries and
messages wait, catalog marks availability as stale after 30 s, and everything catches up when it returns.

## 6. Conclusion

The correctness guarantees hold under load and failures: no overselling and no duplicated effect (M5, M6), admission always
within the rate and the cap (M15), seats freed in time (M8). In the round of sections 2 and 3 the performance targets at the full
peak of the SAD were not met on this machine: M2, M14 at 1,000 polls/s, M3 at 25 payments/s and M16. The measured limit was the
CPU of one process per reservation-service instance (and the memory of the gateways under the full load of the queue), not the
database; the optimisations of section 5 address that point.
