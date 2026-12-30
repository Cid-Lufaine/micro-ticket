# Change audit: initial document vs. current version

Date: 2026-12-29 · Compared: `Software Architecture Document - Event Ticketing Platform.md` (this folder, SAD **v1.5**, the one delivered to
the professor) against `main` at commit `8847400`.

> **Changes after this audit (same day).** There are now 18 events on start again (P3), a new rule R19 with its message `event.sold_out` (the end of the
> queue when everything is sold) and a payment simulator at 80 % approval (IMP-54). The points of 7.3 are corrected and F1 to F8 declared in the SAD, and F6
> was measured. M17 is met since the simulated buyer was corrected (task M28): 1,000 of 1,000 seats in 21 runs. The effect of more instances and of
> killing one is in `../docs/results.md`. The rest of this report describes commit `8847400`.

## 1. Summary

**The architecture we promised is the one we built.** The six services, their data ownership, the virtual queue, the atomic seat assignment and
the uncertain-payment flow did not change. What changed is around that core:

- **Corrected:** gaps and contradictions of the document that only showed when writing the code.
- **Tuned:** parts that did not reach their performance target when measured.
- **Raised:** security, mainly the token signature, which v1.5 left unchecked on purpose.
- **Added:** what a real user needs and the document did not describe (maps by section, notices about friends, artist accounts).
- **Reduced:** three performance targets are not met, and some operational details were not built (sections 6 and 7).

| | In v1.5 | Now | Balance |
|---|---|---|---|
| Business services | 6 | 6 | Same |
| Use cases | 23 | 23 | All present; UC02, UC06 and UC16 grew |
| Business rules | 15 | 18 | None removed; R4, R5, R8, R10, R12 and R14 made more precise; R16, R17 and R18 new |
| Architecture decisions (ADR) | 14 | 14 | None reversed; ADR-03 and ADR-10 adjusted; ADR-12 stays as a design, as announced |
| API operations | 44 | 58 | All 44 kept, 14 new |
| Message types | 13 | 15 | All 13 kept, 2 new (`hold.created`, `event.prices_changed`) |
| Account roles | 2 | 3 | `artist` added |
| Containers (normal run) | 26 | 33 | 7 more, all of support (section 3.2) |
| Memory limits, total | about 7.5 GB | 9.6 GiB | In use at rest: 1.8 GiB |
| Venues / events on start | 9 / 18 | 12 / 6 | More venues, fewer events (12 more with an optional script) |
| Targets that the demo can verify | 18 | 15 met, 3 not | Section 6 |

## 2. How it was done

- The file of this folder has the same text as `docs/SAD-v1.5.pdf`, so the reasons recorded in `docs/decisions.md` refer to it.
- Operations and messages were compared by script with `contracts/`. Containers, limits and venues were read from the running platform; doubtful
  mechanisms were searched in the code.
- The reasons come from `docs/decisions.md`; its identifiers are given (D, IMP, M, K). Where nobody wrote the reason down, this report says so.
- **Not repeated:** the load tests. Their figures are from version 1.2.0 (same day, 31 commits before).
- **Names:** `M1` to `M20` are the targets of the document. Tasks of our plan with the same letter are written "task M9".

## 3. What changed, and why

### 3.1 Behaviour and rules

| # | We said | Now | Why | Source |
|---|---|---|---|---|
| C1 | The signature of the user token is **not verified** in the demo (3.1, 4.5, ADR-10) | Every service verifies signature, issuer and expiry, with the public keys of auth-service kept in memory | Anyone could invent a token and read somebody else's profile. The course asks for an unauthorised-access test | Task M11 |
| C2 | The queue is limited by the **active holds** of the event (R8), but 4.4 speaks of admitted users | It is limited by the active **admission passes** | The document contradicted itself. Each pass allows one hold at most, so the queue can count without asking reservation. Cost: someone admitted and idle takes a place for up to 10 min | D3 |
| C3 | queue-service publishes nothing (table 2.2), but 3.4 lists two messages of it | It publishes `admission.granted` and `admission.ended` | Contradiction: without them reservation cannot check a pass on its own | D1 |
| C4 | The 10 min of inactivity end with the first hold, but no message told the queue | New message `hold.created`; both hold messages carry `pass_id` | Without it the queue would expire people who were already buying, or an old message could end a new pass | D4, D6 |
| C5 | A payment that "does not exist" counts as a failed attempt (S2, 6b), while R10 says platform failures do not | It does not count | R10 wins: it is unfair to punish the buyer for our failure | IMP-19 |
| C6 | Refund when a payment arrives after the order expired | Also when the order had been marked as failed | Any charge without a sale must be returned | IMP-20 |
| C7 | A cancelled ticket lets the person "buy again" (I2), but I3 allows one confirmed purchase per buyer | Whoever **paid** cannot make a second purchase in that event, even after cancelling; they can receive a ticket from a friend. They are told before queueing | The two invariants clashed and I3 was kept. The recorded reason is only to tell them before they wait | IMP-49, K10 |
| C8 | The sale closes "when the event takes place" | At the exact start time, checked by reservation as well: new rule **R16** | It was not said when, and a hold could be paid after the concert had begun | Task M20 |
| C9 | Cancellation window of 48 h, the same for the whole platform (R12) | 48 h by default; each event can have its own | Needed so that reservation applies R12 without asking catalog. The reason for making it per event is not recorded | Task M3 |
| C10 | Prices can change (R14), but no message carried them | Message `event.prices_changed`; each seat keeps the price paid, and that is what is refunded | The catalogue showed one price and reservation charged another | Task M5 |
| C11 | A manager could buy; only the permission table suggested otherwise | Artists and managers cannot queue, buy or have friends: rule **R17** | Whoever sells should not compete for the tickets. Before, a manager could enter the queue | K11 |
| C12 | "Rate limit" on friend requests, without a figure | 5 in 24 h and one per recipient: rule **R18**. Nobody learns whether they were rejected | After a rejection the same person could insist without limit | K12, IMP-52 |
| C13 | Only one event per venue and day (R13) | Same rule, and the date must be the real day of the show at the venue | It could be bypassed by sending another date | Task M13 |

### 3.2 Architecture and deployment

| # | We said | Now | Why | Source |
|---|---|---|---|---|
| A1 | reservation-service does everything in one process per instance | Two instances answer requests and a separate `reservation-worker` does the background work | Measured: the process used a whole CPU core. At the lowest load level, the slow holds (p95) went from 1,588 to 78 ms (one run) | Task M16 |
| A2 | 1 instance of queue-service | 2 | One reached its limit at about 390 queries per second | IMP-32 |
| A3 | Gateways with 128 MB | 512 MB | With 128 MB the system killed them under load | IMP-33 |
| A4 | Traefik serves the web pages | A separate nginx does | Traefik cannot serve files: it was an error in the document | IMP-13 |
| A5 | 1.4 s of waiting per payment attempt | 1.2 s | With three attempts the answer took 4.9 s, almost at the 5 s limit of the client | IMP-25 |
| A6 | The reservation database is in the network of the event | It has a private network | The document asked for both things; the stricter one was chosen | IMP-3 |
| A7 | Every availability query reads Redis | Each instance also reuses its last answer for 0.5 s | At 1,000 queries per second it answered 356, with a p95 of 2,470 ms. Now it holds the 1,000 | Task M10 |
| A8 | Messages of the queue saved in a database table | In Redis, in the same operation as the change | queue-service has no SQL database (ADR-03) | D2 |
| A9 | Update test from v1.0.0 to v1.1.0 of catalog | From v1.0.1 to v1.1.0, retiring the old instances little by little; also tested in reservation | v1.0.0 lost some requests during the change | Task M9 |
| A10 | Daily backup to an external disk | `backup.sh` and `restore.sh`, run by hand; restoring was tested (72 s) | Scheduling it depends on the machine of whoever operates it | Task M15 |

The 7 extra containers: a second queue-service, the worker, three read-only proxies so that no gateway or log collector touches Docker directly
(IMP-5, IMP-30), and two that give our error format when a gateway fails (IMP-27).

### 3.3 Data and presentation

| # | We said | Now | Why | Source |
|---|---|---|---|---|
| P1 | 3 venues per city: 20,000, 5,000 and 1,000 seats | 4 per city: 20,000, 5,448, 1,945 and 900 | To show four shapes of venue and a medium size. The exact capacities come from the drawn layouts | IMP-47, task M17 |
| P2 | The largest venue has 6 zones | 6 prices, split into 54 sections | A map of 3,300 seats per zone cannot be used on a screen | Task M17 |
| P3 | 18 events on start | 6; 12 more with `seed_events_tickets.py` | The reduction has no recorded reason. With the optional script there are 18 again | IMP-47, K10 |
| P4 | 5,000 test users | 500 accounts with names, up to 1,135; the 5,000 are created only for the load tests | A demo with recognisable people and friendships; the load does not need them | K6, K13 |
| P5 | "Minimal" web clients | 15 pages with light and dark themes, a map by occupancy and a manager console | Usability, asked for while testing it. The course did not require it | K3 to K5, K9, tasks M18 to M21 |

## 4. What was added

| Added | Why | Source |
|---|---|---|
| Live map of taken seats, coloured by section; only the chosen section is downloaded | People chose seats already taken and got an error. In the largest venue, opening the map went from 1,262 to 53 KB | IMP-46, task M18 |
| List of friends who can receive a ticket, with the reason when they cannot | Avoids an error when confirming | IMP-49 |
| Notices in the queue: a friend is already choosing, or bought your ticket | Avoids waiting for nothing | IMP-48 |
| Role `artist`, who offers their own concerts | To separate the artist from the administrator. The detailed reason is not recorded | K11 |
| Reject a friend request | The document only had accept | K10 |
| Publish an event | The document had a draft state and no way out of it | Task M1 |
| Log out, and theft detection of the session token | Completes the 7-day session | IMP-37 |
| Music genre and type of venue as filters | For the catalogue page | Task M19 |
| The queue opening can be set per event | To prepare tests and demos | IMP-45 |
| Test accounts and events on start, with seats taken by demand | So that the demo is not empty. **Events created by hand start empty** | IMP-50, IMP-51 |
| Tools: logs in Grafana, data viewer, one-command start, operations guide | Operation and review by others | README |

The 14 new operations: `GET /v1/venues` and `/v1/venues/{id}/plan`, `GET /v1/events/{id}/plan`, `GET` and `PATCH /v1/manager/events/{id}`,
`POST .../publish`, `GET /v1/seat-map/{id}`, `GET /v1/beneficiaries/{id}`, `POST /v1/friends/requests/{id}:reject`, `POST /v1/auth/logout`,
`POST /internal/v1/accounts`, `GET /psp/charges/{ref}`, and the two of `/health` (v1.5 described them in 4.3, outside the API tables).

## 5. What did not change

- **No seat is sold twice:** one conditional `UPDATE` over the chosen seats, all or nothing (ADR-01). 0 violations in the 48 final runs.
- **Retries have no double effect:** `Idempotency-Key`, checked before the admission pass (ADR-08).
- **Anti-scalping policy:** one ticket per person, 1 to 6 adjacent seats, friends of at least 24 h, no transfer (R3, R4, R6, R7).
- **One store per service**, messages with outbox, retries and a queue for the failed ones (ADR-05, ADR-06).
- **Uncertain payment** resolved within 120 s and never shown as paid before it is (ADR-07).
- **Two stacks on one host** and browsing that survives the fall of the purchase side (ADR-11).
- **Technology:** the same main tools, without replacing any.

## 6. Targets promised and results

| Target | Result | Met |
|---|---|---|
| M1, M4, M7: browsing | p95 of 89 ms, 0 % errors, data at most 1.7 s old (p99) | Yes, with 2 instances |
| M2, M3: hold and pay | p95 of 182 and 719 ms at the highest passing level | Yes, up to 550 queue queries/s; payments measured at 24/s instead of 25 |
| M5, M6: overselling, double effect | 0 | Yes |
| M8, M9, M10, M12: expiry, recovery, isolation, uncertain payment | 5.5 s, 8 s, 100 %, 117.6 s | Yes |
| M11: unauthorised access | 41 of 41 attempts rejected (26 in the written experiment) | Yes |
| M13: update and rollback | 0 failed requests | Yes |
| M15: admission control | 0 violations | Yes |
| M20: login | p95 of 143 ms at most (measured on 2026-12-07) | Yes |
| **M14: queue at 1,000 queries/s** | Holds up to about 550; 16 to 18 s with 10,000 people waiting | **No** |
| **M16: errors at the peak** | 0 % up to 550/s; 15 % with 10,000 waiting | **No** |
| **M17: sell out** | 972 to 1,000 of 1,000 seats; complete in 1 of 3 runs | **No** |
| M18, M19 | Real context | Not verifiable, as announced |

M14 and M16 fail because of the memory of the edge gateway and the capacity of the queue. In M17 some payments were answered 503 and the simulated
buyers had left when those seats were freed. The targets were not lowered after measuring.

## 7. What was promised and is not there

### 7.1 Already declared (SAD 1.6, sections 7.2 and 7.3)

One stack per event on its own hosts, settling and autoscaling (v1.5 already left them out of the demo); encryption between services and at rest,
tracing and CAPTCHA (v1.5 listed them as planned); load generator on a second machine; sales of 20,000 seats under load.

### 7.2 Found in this audit, not declared anywhere

| # | v1.5 says | Reality | Weight |
|---|---|---|---|
| F1 | An alert when a queue of failed messages has something, and a script to send them again (3.4) | The metric is on the dashboard; there is no alert and no script | Medium |
| F2 | A list to block accounts at once (ADR-10) | Does not exist: a token is valid until it expires, 15 min at most | Medium |
| F3 | Maximum request size at the entry (TB1) and a cap of simultaneous requests per instance (4.4) | No configuration of either was found; there are limits per IP, per account and of database connections | Medium |
| F4 | 504 if a request takes more than 5 s (4.4) | The 5 s are applied by the web client; the gateways only limit the connection (1 s) | Low |
| F5 | Metric `availability_staleness_seconds` (4.6) | Does not exist, and SAD 1.6 still lists it as implemented. The age was measured in E7 | Low |
| F6 | E2 also compares catalog with 4 instances and a normal load of 200 users | `results.md` only has 1 and 2 instances, and no normal-load run | Medium: the course asks to compare normal and peak |
| F7 | Images for amd64 and arm64 (1.5) | No sign that arm64 was built or tested | Low |
| F8 | Add friends with an internal code (R5, "can also be used") | Only by email | Low |

### 7.3 The current SAD (1.6) is out of date in some points

- Section 1.1 says 3 venues per city and 9 in total; there are 4 and 12. Section 1.5 is right.
- Section 2.4 gives 128 MB to Traefik and to the event gateway (they have 512) and a total of 7.5 GB (it is 9.6 GiB).
- Sections 2.4 and 4.1 still say that Traefik serves the static files (A4).
- `experiment-4-access.md` describes 26 checks; the script now does 41.

## 8. Why we changed: the pattern

| Reason | Changes | Lesson |
|---|---|---|
| The document contradicted itself or left a gap | C2 to C8, C10, C13, A4, A6, A8; publish an event | Six decisions were taken **before** coding (`decisions.md`, D1 to D6) |
| We measured and did not reach the target | A1, A2, A3, A5, A7, A9 | The first round failed M2, M3 and M16; the design held, the process layout did not |
| Security or abuse | C1, C11, C12 | The simplification of v1.5 was not acceptable for the access experiment |
| Using it as a real person | Map, notices, menus, artist role, themes | It is the largest visible change and the one farthest from the document |
| Simplifying the demo | C9, A10, P1 to P5 | Has to be declared, not hidden |

**To explain it in one sentence:** we kept the architecture, corrected what the document had wrong, changed the deployment where the measurements
asked for it, and added what was missing to use it.

## 9. Recommended next steps

1. Correct the points of 7.3 and declare F1 to F8 in section 7 of the SAD. It is only text.
2. F6: run the normal load and catalog with 4 instances. It is the only gap that touches a requirement of the course.
3. F1: a small script to resend failed messages and one alert rule.
4. Prepare the answer for M14, M16 and M17: they are the first thing a reader will ask about.
