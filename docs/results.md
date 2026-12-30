# Results — validation and experiments

Results of experiments E1, E2, E3, E6 and E7 of SAD 6 against the targets of SAD 1.6. E4 and E5 have their own documents
(`experiment-4-access.md`, `experiment-5-upgrade.md`). The thresholds are those of the SAD (M2 with the
demo value, see below); none was adjusted after measuring.

## Final results on the integrated stack (2026-12-29)

Measured on the delivered version (1.2.0) with every service running, on the machine of section 1. Three runs of each
scenario, 48 in total; aggregated table in `docs/results-final-data.txt`. Same scripts, thresholds and scenarios as before; new:
E7 and the catalogue phase. The numbered sections below keep the round of 2026-12-03, before catalog and profile joined and before
the changes of M16. **Values are median [min–max] of the three runs.**

| Target | Goal | Result | Met? |
|---|---|---|---|
| **M1** p95 of the availability query | ≤ 250 ms at 1,000/s | 89 ms [81–100] with 2 catalog instances; 237 ms [37–620] with 1 | **Yes with 2**; with 1, in 2 of 3 runs |
| **M2** p95 of `POST /v1/holds` | ≤ 600 ms with 50 admitted/s | 89, 136 and 182 ms at the three levels; worst run 258 ms | **Yes** up to 550 polls/s |
| **M3** p95 of checkout | ≤ 3 s at 25 payments/s | 588, 634 and 719 ms at 24 payments/s, all the test offers | **Yes at 24/s** |
| **M4** errors when browsing | < 0.5 % | 0 % in the 6 runs | **Yes** |
| **M5, M6** overselling, duplicated effect | 0 | 0 in the 48 runs | **Yes** |
| **M7** p99 of the age of the availability | ≤ 5 s | 1.7 s [1.6–1.8] with 2 instances, 2.2 s [1.9–2.7] with 1 | **Yes** |
| **M8** seats free after expiring | ≤ 15 s | at most 5.5 s (300 of 300) | **Yes** |
| **M9** recovery after a crash | ≤ 30 s until ready | 8 s after starting again the whole purchase side | **Yes** |
| **M10** availability queries with the purchase side down | ≥ 99 % | 100 % (12,613 of 12,613 while it was down) | **Yes** |
| **M12** uncertain payment resolved | ≤ 120 s | EXPIRED_UNPAID after 117.6 s, late success refunded (one run) | **Yes** |
| **M14** p95 of joining and polling | ≤ 200 ms at 1,000 polls/s | 106 and 45 ms at 549 polls/s; 16 and 18 s with 10,000 waiting | **No** (yes up to 550/s) |
| **M15** admission control | 0 violations; "queue full" ≤ 200 ms | 0 violations; 30 ms [27–37] | **Yes** |
| **M16** 5xx in holds and checkout | < 1 % | 0 % in the 9 runs up to 550 polls/s; 15 % [8–17] with 10,000 waiting | **No** (yes up to 550/s) |
| **M17** sell-out | sold = capacity | 992 of 1,000 [972–1,000] in this round. With the corrected simulated buyer and 80 % approval, 1,000 of 1,000 in 21 of 21 runs, 3 of them in this configuration (see "Selling every ticket") | **Yes** in the later round |

### Opening peak (E2)

Window 120–180 s (`full`: 135–250 s), admission at 50/s with a cap of 1,000.

| reservation, level | Polls/s | Holds created/s | M2 p95 (ms) | Payments/s | M3 p95 (ms) | Join / poll p95 (ms) | M16 % |
|---|---|---|---|---|---|---|---|
| ×2, u75 | 288 | 48.6 | 89 [76–226] | 24.6 | 588 [576–763] | 22 / 14 | 0 |
| ×2, u150 | 399 | 48.5 | 136 [109–258] | 24.1 | 634 [612–849] | 46 / 25 | 0 |
| ×2, u300 | 549 | 47.6 | 182 [175–188] | 24.2 | 719 [705–764] | 106 / 45 | 0 |
| ×1, u75 | 288 | 35.9 | 1,432 [1,219–1,518] | 17.8 | 3,213 [2,920–3,358] | 13 / 9 | 4.0 [2.9–13.6] |
| ×2, full (10,000 waiting) | 660 answered | 10.7 | 12,524 [9,808–14,644] | 5.3 | 9,367 [7,302–11,976] | 16,180 / 17,931 | 15.4 [8.4–16.8] |

- **Scaling.** With one API instance its process is at 91–105 % of a core and the targets are missed; with two, each uses 71–82 %.
- **The limit is now the queue.** With 10,000 people waiting, Traefik restarts five times per run for lack of memory
  (IMP-33) and the queue answers late or not at all. In that state holds are also worse than in the first round: those who are admitted
  cannot get through the same gateway. No level between 550 polls/s and 10,000 people waiting was measured in this round.

### Last seats (E1, 3 repetitions)

a: one winner and 199 × 409 in each. b: 2 to 6 holds over the 10 seats, none with two owners. c: 40 keys × 5 attempts, one hold per
key. d: both payments of each order end the same. e: 1,000, 972 and 992 sold of 1,000. In the two repetitions that did not sell out,
88 and 2,538 payment attempts were answered 503 (in the second one, 2,231 because the circuit breaker towards payment was open); those
seats were held until they expired and the simulated buyers had already given up. Later an error was found in those buyers and corrected: see "Selling every ticket".

### Failures (E3, E6)

- **One of the two reservation instances killed (E3b):** 23 to 25 requests of about 1,224 answered 503, all within 1.7 s of the
  `kill`. The 600 repetitions returned the same hold in the three runs.
- **Both queue instances killed (E3d):** nobody could join for 22 s, 16 of them with the containers stopped (106 to 108 answers 503). The 600
  holds of those already admitted had no error.
- **The whole purchase side killed (E3c):** gateway, two reservation instances, worker and database, for 21 s, with 200 availability
  queries per second: all answered 200, before, during and after, with a p95 of 23 to 37 ms. Every container was ready 7.5 to 8.0 s after
  `docker start`.
- **Payment without an answer (E3a, `verify_h3.sh`, one run):** `202 PAYMENT_UNCERTAIN` in 1.0 s; paid after 8.1 s when the success
  arrives, EXPIRED_UNPAID after 117.6 s when it does not; with payment-service stopped the breaker opens and the holds are kept.
- **Expiry and three declined payments (E6):** the same as in section 3.6 in the three runs.

### Browsing (E7 and the catalogue phase)

1,000 availability queries per second for 65 s while other accounts hold and cancel; M7 is the time from the answer of the hold until the
public availability shows it. The first measurement gave 356 queries/s with a p95 of 2,470 ms: every query went to the database. Now the
route reads Redis first and each instance reuses its last answer for 0.5 s.

### Scaling with more instances (2026-12-29 and 30)

What the same laptop gives when its 16 logical CPUs are shared among more instances (`VARIANT=max`: queue ×8, api-gateway ×4, reservation ×4,
payment ×3, more memory). It is a variant for tests: of all this, the normal configuration only took the three payment instances (IMP-55); in the tables below "normal"
still means one unless it says otherwise. No invariant was violated in any run. Tables:
`docs/results-max-data.txt` (first round, 63 runs, simulator at 70 % approval, one payment instance) and `docs/results-scaling-data.txt` (second
round, 27 runs, 80 %, IMP-54). Median [min–max] of three runs.

**10,000 people waiting**

| | Normal configuration, 70 % | Whole machine, payment ×1, 70 % | Whole machine, payment ×3, 80 % |
|---|---|---|---|
| Polls/s answered | 660 [574–665] | 896 [836–931] | 832 [628–879] |
| Join / poll p95 (s) | 16.2 / 17.9 | 3.5 / 2.9 | 4.6 / 2.5 |
| M2 p95 (s) | 12.5 | 2.2 | 2.3 [1.9–2.6] |
| Holds created/s | 10.7 | 34.4 | 34.3 [34.2–38.1] |
| M3 p95 (s), payments/s | 9.4, 5.3 | 4.8, 17.7 | 3.4 [3.3–4.1], 17.6 |
| M16 | 15.4 % [8.4–16.8] | 3.0 % [1.7–8.0] | 1.0 % [0.6–2.8] |
| Restarts of Traefik | 5 per run | 0 | 0 |

Three times as many holds and payments and far fewer errors, but M2, M3, M14 and M16 are still not met at this level: the virtual machine uses about
1,450 % of its 1,600 % and the generator is part of it. The machine is the limit, no longer one service.

**More instances are not always better.** At about 540 polls/s the normal configuration is faster (M2 p95 182 ms against 388, poll 45 against 164):
the CPUs are the same and there are more processes to share them.

**Browsing.** At 1,000 queries/s catalog meets M1 with 2 instances (44 ms) and with 4 (66 ms [53–80]); with 1 the p95 was 504 ms [31–761]. At a normal
load of 50 queries/s it is 6 ms. **Only the edge.** With the normal instances and more memory for the gateways (`VARIANT=edge`), Traefik does not
restart and those already admitted buy with an M2 p95 of 320 ms [268–1,504], but about half of the polls of the queue get a 503.

### Selling every ticket (E1 e, M17, R19)

**The simulated buyer had an error and was corrected.** After a payment answered 503 it forgot which seat it was holding: at the end everybody asked for sold
seats and nobody for the free ones. Now it pays the same hold again, which is what the web client offers. This explains part of the earlier
failures of M17, so those results and these are not comparable. The goal and the services were not changed.

1,500 buyers, 1,000 seats, 80 % approval. **The 1,000 seats were sold in the 21 runs**, those of the next tables included.

| Configuration | payment | Time from the first to the last payment (s) | M16 | Runs in which the circuit breaker opened |
|---|---|---|---|---|
| Normal | ×1 | 28 [26–62] | 0 % [0–28.7] | 1 of 3 |
| Normal | ×3 | 27 [26–31] | 0.1 % [0–1.1] | 0 of 3 |
| Whole machine | ×1 | 82 [49–83] | 43 % [15–52] | **3 of 3** |
| Whole machine | ×3 | 28 [26–28] | 0 % [0–0.03] | 0 of 3 |

- **What the instances solve.** At 30 to 35 payments/s a single payment-service exceeds its limit of 1.2 s per attempt. The circuit breaker opens for
  30 s and everybody gets `503 payment_unavailable`, although the seats are kept. With three instances, each at about 25 % of a core, it did not happen.
- **What they do not solve.** With one instance everything is also sold, only later and with errors on the way. The sell-out itself came from the
  corrected buyer. The effect of going from 70 % to 80 % was not measured apart.
- **Scaling one service moves the limit to the next.** With reservation ×4 and one payment instance the sale was slower than in the normal configuration.
- With admission at 50/s, 1,000 buyers need at least 20 s: more instances cannot make the sale much shorter than these 26 to 28 s.

**Those left without a ticket are told.** 3,000 buyers for 1,000 seats, whole machine, three runs: 1,000 sold in 25 to 29 s without a 5xx in holds or
payments. 1,621 to 1,730 buyers got `409 sold_out` when they tried to join. Those waiting in the queue learned it at most 3.5 s after the last sale.
The rest had already been admitted and ended without a ticket. The generator, one process at 100 % of a core, set the pace of the arrivals: the join
times of this scenario do not measure the system.

### One instance killed on purpose

`kill -9`, and `docker start` 15 s later. Three runs of each; no invariant violated.

| What is killed | What people see | Configuration |
|---|---|---|
| 1 of 2 queue instances (E3e) | 4 to 6 answers 503 among joining and leaving, all in the first 1.4 s; then everything works with one. The 600 holds, without error | Normal |
| All the queue instances (E3d) | Nobody can join for about 25 s (115 to 118 answers 503); the 600 holds of those already admitted, without error | Whole machine |
| 1 of 4 reservation instances (E3b) | 14 to 17 answers 503; the 600 repetitions return the same hold | Whole machine |
| 1 of 3 payment instances in the middle of a sell-out (E3f) | The 1,000 seats are sold in the three runs. In two, in 28 and 29 s without errors; in the other the breaker opened and it took 48 s, with 1,823 answers 503 | Whole machine |
| 1 of 3 payment instances in the middle of a sell-out, six runs | The 1,000 seats are sold in all six, in 29 to 45 s; M16 1.3 % [0.5–19.1]. The breaker opened in two of them (1,099 and 924 answers `payment_unavailable`) | Normal with payment ×3 |
| The whole purchase side (E3c) | Browsing goes on: 14,000 of 14,000 queries answered 200 in each run | Whole machine |

Several instances turn an outage into a second of errors. The payment case shows the condition: the instances left must be able to carry the
whole load. Two were enough in six of the nine runs, without much margin.
These runs also showed a defect, corrected: if payment dies in the instant in which reservation connects, the buyer got a 500 (one request). Now it is
retried with the same key, like any other cut. The last three of the six runs have the correction.

### What is needed to scale further

1. **payment-service with 3 instances**: done in the normal configuration (IMP-55). A fourth would give the margin that is missing when one is lost.
2. **More hosts.** The laptop is at its limit. The event stack is already a separate project and can go to its own host (ADR-12); auth-service is the
   next to grow for logins (99 % of a core at 20 logins/s).
3. **The generator on another machine**, to know the real limit.
4. **Fewer polls:** a longer `poll_after` for those far from their turn, or notices pushed by the server. The queue is what fills the edge.
5. **Limits shared between gateways.** The limits per account are kept in each api-gateway: with 4 replicas they allow twice as much as with 2.
6. **Databases.** reservation_db is one per event and was not the limit here; with more instances its connections must be counted.
7. **Autoscaling** is not implemented: today the operator chooses the number of instances before the sale.

### Limits of this measurement

The generator still runs on the same machine. Three runs per level show the spread, not a fine median. The comparison with 10,000 waiting changes two
things at once (payment instances and approval), so the difference between its last two columns has no single cause. The first runs of "payment ×3" had
only one instance because of an error in the script, and the first three of 3,000 buyers kept insisting after being told: neither is counted
as such (the second ones do count as sales, `fix-buyers3000`). In four runs the final query of invariants failed for lack of shared memory; the
query covers the whole database and the next run passed it. reservation_db now has 256 MB of shared memory instead of 64. E3b of the first round was measured after the rest: its first three attempts did not kill
any instance, because the script used a fixed container name, and are not counted.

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

## 2. Summary of the first round (2026-12-03)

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
part "nothing HELD after expiring" is met in all 10. The generator was not changed in this round; the error of its buyers was found on 2026-12-29.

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
level**: enough to see the change. The final results at the start of this document repeat it with three runs.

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
within the rate and the cap (M15), seats freed in time (M8). In the first round the purchase was limited by the CPU of one process per
reservation-service instance; with the changes of section 5.1, M2, M3 and M16 are met up to 550 polls/s with 50 admissions per second.

Two targets are not met on this machine: M14 at 1,000 polls/s and M16 with 10,000 people waiting, both because of the memory of the edge gateway and the
capacity of the queue. M17 is met since the simulated buyer was corrected. With more instances the errors with 10,000 waiting go from 15 % to
1 %, and killing one instance costs about a second of errors when the others can carry the load.
