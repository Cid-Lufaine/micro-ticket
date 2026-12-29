# Software Architecture Document — Event Ticketing Platform

TicketGuard sells event tickets in 3 cities under an anti-scalping policy and is split into 6 independently deployable services.

| Field | Value |
| --- | --- |
| Project | TicketGuard — Project 01: Resource Reservation Platform |
| Chosen topic | Event ticket sales |
| Group members | Miguel Enrique MENDOZA CHAVARRIA<br>Makoto MATHIOT<br>Mario Cesar VELEZ ZAMARRON<br>Tzyy Shyuan YANG |
| Version | 1.5 |

## 1. Context, scope and requirements

### 1.1 Domain and usage context

TicketGuard sells tickets for live events (concerts, theatre, sports; a concert is the reference case, and the platform makes no distinction between kinds of event) under an anti-scalping policy. The limited resource is a seat of a given event (event_id, seat_id): each seat can be sold once, and the number of seats is fixed by the venue. It operates in 3 reference cities (Mexico City, Monterrey and Guadalajara; configurable) with 3 venue classes per city, i.e. 9 venues. Venues and their seat layouts are reference data loaded by a seed script.

What distinguishes this context from other groups that choose the same topic is the scalping problem: popular events sell out in minutes and scalpers buy in bulk. The platform answers with three mechanisms: a virtual queue at sale opening, a limit of one ticket per person per event, and named gifts to previously registered friends, which prevent later transfer. These rules shape the data model (one claim per person and event), the workload (a concentrated opening) and the security model (tickets belong to a named holder).

Terminology: a user selects seats and they are held for 10 minutes; paying within that time turns the hold into a sale. Holding without paying is not a product feature, so "reservation" in this document always means that temporary hold (the services and endpoints keep the names reservation and holds).

| Class | Venue type | Reference capacity | Zones |
| --- | --- | --- | --- |
| A | Arena / stadium | 20,000 seats | 6 |
| B | Theatre / auditorium | 5,000 seats | 4 |
| C | Club / small hall | 1,000 seats | 2 |

### 1.2 Actors and use cases

| Actor | Description | Account required |
| --- | --- | --- |
| Visitor | Browses the catalogue, events, prices and availability | No |
| User | A Visitor whose email verification is complete: joins the queue, selects and pays for seats, manages friends, views and cancels own tickets | Yes (email verified; assumed successful in the demonstration) |
| Manager | Creates events and manages only the events they created: pauses and resumes sales, changes zone prices (only while the sale is paused), cancels the event with a 100 % refund, sales totals. Cannot close a sale | Yes, role manager |
| Operator | Person who runs the platform and reads metrics and logs; not an end user | Local access only |

An account that has not completed email verification is not a User: it only has Visitor access. In the demonstration the verification is assumed successful at registration, auth-service only checks that the email is not already registered (it creates the credentials and profile-service then creates an empty profile), and password recovery sends a reset link that is assumed to be received. Friend invitations to people without an account are also sent by email and assumed delivered. No email provider is modelled as an actor: emails are written to a log. Expiry of holds and payment reconciliation are background jobs inside reservation-service, not actors.

#### Use case diagrams

The use cases are split in two diagrams to stay readable. A User can also perform every Visitor use case (UC01 to UC05). The catalogue below links each use case to the service that implements it.

![Figure 1](images/figure-01.png)

*Figure 1. Use cases of the Visitor and the Manager.*

Reading guide: solid lines link an actor to a use case. Hold expiry (UC21) and payment reconciliation (UC22) are internal jobs of reservation-service and have no actor; they appear only in the catalogue below.

![Figure 2](images/figure-02.png)

*Figure 2. Use cases of the User (verified account), including the «include» and «extend» relations.*

UC09 includes the admission obtained in the queue (UC07); UC09 also includes the assignment of seats to friends (UC10); UC12 extends UC11 and is the way a client resolves an uncertain payment outcome.

| UC | Use case | Actor | Service | Key rule or note |
| --- | --- | --- | --- | --- |
| UC01 | Browse catalogue and events | Visitor, User | catalog | R1; filters by city, venue class and date |
| UC02 | Check availability and seat map | Visitor, User | catalog | Copy at most 5 s old; indicative (M7) |
| UC03 | Register account | Visitor | auth | Unique email; verification assumed successful, the Visitor becomes a User |
| UC04 | Recover password | Visitor | auth | Reset link assumed received (written to a log) |
| UC05 | Log in | Visitor | auth | Access JWT 15 min, refresh token 7 days |
| UC06 | Manage friends | User | profile | R4, R5: up to 50; mutual acceptance; invitation by email if the person has no account |
| UC07 | Join virtual queue | User | queue | R8: one entry per user and event; at most 3 × the event capacity; otherwise "queue full" |
| UC08 | Check queue status or leave | User | queue | Polling interval set by the server |
| UC09 | Select and hold seats | User | reservation | R7, R9: the user picks 1 to 6 contiguous seats of one row, assigns them and presses Hold; all or nothing; held 10 min; needs the admission pass |
| UC10 | Assign friends to seats | User | reservation, profile | R6: each seat goes to the buyer or to a friend; the form lists only linked friends and the server re-checks them locally |
| UC11 | Pay (checkout) | User | reservation, payment | R11; idempotent; simulated gateway |
| UC12 | Check order status | User | reservation | Resolves PAYMENT_UNCERTAIN |
| UC13 | View my tickets | User | reservation | As holder or as payer |
| UC14 | Cancel a ticket | User (holder) | reservation | R12: up to 48 h before the event |
| UC15 | Cancel hold | User | reservation | Releases the held seats; counts as a failed attempt (R10); to choose other seats the user cancels and holds again |
| UC23 | View and edit my profile | User, Manager | profile | Name, phone and city; email and password are changed through auth |
| UC16 | Create event | Manager | catalog | R13: one event per venue per day; the creator becomes its owner |
| UC17 | Pause or resume sale | Manager (owner) | catalog | R14: ON_SALE and PAUSED; pausing only until 48 h before the event; a manager cannot close a sale |
| UC18 | Change zone prices | Manager (owner) | catalog | R14: only while the sale is paused or in draft |
| UC19 | Cancel event (100 % refund) | Manager (owner) | catalog, reservation, payment | R15: every sold ticket is refunded in full (simulated); holds are released |
| UC20 | View own events and sales totals | Manager (owner) | catalog, reservation | Only the events they created; free, held and sold per zone |
| UC21 | Expire holds and release seats | Internal job | reservation | Seats FREE within 15 s (M8) |
| UC22 | Reconcile uncertain payments | Internal job | reservation, payment | Every 10 s, for at most 120 s |

### 1.3 Business rules

Rules are numbered for traceability. The last column says which service enforces each rule.

| ID | Rule | Enforced by |
| --- | --- | --- |
| R1 | The catalogue, events and availability are public: browsing needs no profile. | catalog (public routes) |
| R2 | Only verified accounts can act as Users (queue, hold, pay). An account becomes a User once its email is verified; the verification is assumed successful in the demonstration. Checking an official identity document is an optional extension. | auth (verified flag in the token), queue, reservation |
| R3 | One ticket per person per event: a person can be the holder of at most one ticket (held or sold) for the same event. A buyer can have only one active or confirmed hold per event, so one account buys at most 6 tickets for an event. | reservation (invariants I2, I3) |
| R4 | Each user can have up to 50 friends. A friendship needs acceptance from both sides and must exist at least 24 h before sale opening to be used for that event (anti-fraud assumption). | profile |
| R5 | A friendship request is addressed to an email address. If that email belongs to an account, the request appears in that user's account (an internal code can also be used). If it does not, an invitation email is sent saying that anyone who does not know the sender or does not want the invitation can ignore it; to accept, the person must first create an account, after which the pending request is shown to them. Pending invitations expire after 7 days (assumption) and the answer to the sender is the same whether or not the email has an account. | profile |
| R6 | A user buys tickets for himself or herself and for friends in his or her list (the beneficiaries). The buyer pays, and each ticket is issued in the beneficiary's name and appears directly in that account. There is no transfer or resale operation. | reservation, profile |
| R7 | A hold covers 1 to 6 seats of the same zone, each for a different beneficiary (the buyer and up to 5 friends); the limit of 6 is configurable. The user chooses the seats on the seat map, assigns each seat to the buyer or to a friend chosen from a list that shows only linked friends, and presses Hold; the server still checks every beneficiary against its own copy of the friendship list and rejects the whole hold (422) if one is not linked; they must be contiguous in the same row. The hold is all or nothing: if any chosen seat is no longer free, or the row has no block of the requested size, nothing is held (409). There is no seat swap: to choose other seats the user cancels the hold and holds again. | reservation |
| R8 | Virtual queue: it opens before the sale (configurable; assumed 15 min) and admission starts at sale opening, at a configurable rate and while the active holds of the event are below a configurable cap. A user has one queue entry per event, stored by queue-service and bound to the user's profile: refreshing the page or opening the account on another device returns the same entry, with the same position and waiting time, and a user cannot wait twice with the same profile. An admitted user receives an admission pass for that event, bound to the profile, that allows creating holds. The pass does not expire by time once the user has made the first hold: it ends when the user pays, when the third failed attempt happens (R10), or when the user leaves. The inactivity limit (10 min) counts from the moment the user leaves the queue, never while waiting. The queue holds at most 3 × the capacity of the event; beyond that new users see a "queue is full, try again in a few minutes" page. If nobody is waiting, the user passes straight through. | queue |
| R9 | Holding seats keeps them for 10 min. Within that time the user must pay; the beneficiaries are already fixed when the hold is created. While a payment is being processed the expiry can be extended by at most 120 s. If the holding step itself fails or degrades, no seat stays held and the attempt does not count (R10). | reservation |
| R10 | A hold that ends because of the user releases its seats and counts as one failed attempt: it expired without payment, the payment was declined, or the user cancelled it (cancelling counts). Failures caused by the platform (a service down, a payment the system could not resolve) do not count. The user can select seats again without queueing, up to 3 failed attempts per admission; after the third the user returns to the back of the queue. | reservation, queue |
| R11 | A sale is confirmed only with a successful payment; then the named tickets are issued. The payment method is simulated (card data is never handled): the simulator approves 70 % and declines 30 % of charges at random, which keeps the process simple without changing the architectural behaviour. | reservation, payment |
| R12 | Cancellation: only the holder can cancel a ticket in his or her account, up to 48 h before the event (a platform-wide, configurable window). The cancellation policy (refund conditions) is decided by each event's manager and is out of scope. When a ticket is cancelled its seat returns to inventory and the simulation issues a full refund to the payer, to exercise the compensation mechanism. | reservation, payment |
| R13 | A venue hosts at most one event per day. A manager can pause, change prices or cancel only the events they created, and sees only those events and their sales totals; for other managers those events answer 404. A manager cannot close a sale. | catalog, reservation (owner from event.published) |
| R14 | Prices can only be changed while the sale of the event is paused or in draft, to avoid errors. A manager can pause a sale only until 48 h before the event; after that the sale cannot be paused and prices are frozen. A hold keeps the price it was created with, so a pause or a price change never affects a hold already created. | catalog (status and time check), reservation (price kept in the hold) |
| R15 | A manager can cancel an event of his or her own (assumed allowed until the event starts). Cancelling the event closes its queue, releases the active holds and cancels every sold ticket with a full simulated refund to each payer (100 %, regardless of the 48 h window of R12). Event sale states are DRAFT, ON_SALE, PAUSED and CANCELLED; CLOSED is set only automatically when the event takes place; sold out is derived from availability. | catalog (status), reservation, payment (refunds) |

### 1.4 Delivered scope, user journeys and acceptance criteria

| Delivered (MVP) | Optional extensions |
| --- | --- |
| Catalogue filtered by city, venue and event, with availability and seat map | Email or push notifications (including real email delivery for verification and password recovery) |
| Registration (verification assumed successful), password recovery and login (auth); profile view and edit, and friends list (profile) | Real identity verification (official document) |
| Virtual queue with rate-limited admission |  |
| Seat selection and hold (10 min, all or nothing) and beneficiary assignment | CAPTCHA, mTLS between services, encryption at rest, OpenTelemetry tracing (see section 4) |
| Simulated payment with idempotency and uncertain-outcome handling |  |
| Ticket issuing, viewing and cancellation by the holder |  |
| Manager web interface and API: own events only; pause and resume, prices while paused, cancel event with 100 % refund, sales totals |  |
| Health checks, metrics, structured logs and correlation identifiers |  |

Out of scope: venue rental (rental requests, deposits), refund policy, real payments, and any transfer or resale of tickets. Project deliverables (source code, OpenAPI and compose files, a database with test data per service, documentation) are tracked separately from the functional scope.

#### User journeys and acceptance criteria

| ID | Journey (actor) | Acceptance criteria | Use cases and targets |
| --- | --- | --- | --- |
| UJ1 | Browse and check availability (Visitor) | Events by city and per-zone availability are returned without an account; availability is at most 5 s old; browsing keeps working while reservation or payment are down. | UC01, UC02; M1, M4, M7, M10 |
| UJ2 | Register, recover password and log in (Visitor) | A duplicate email is rejected (409); an account that has not verified its email has Visitor access only and cannot join a queue; a reset link lets the user set a new password; login returns a 15-min JWT. | UC03 to UC05; M11 |
| UJ3 | Add a friend (User) | The request is addressed to an email; if the person has no account they receive an invitation and must register first; both sides must accept; the 51st friend is rejected (409); a friendship younger than 24 h before sale opening is refused for that event. | UC06 |
| UJ4 | Queue and admission (User) | A user has a single entry per event and keeps place and waiting time after a refresh or on another device; position is visible; an admitted user gets an admission pass that lasts until payment, the third failed attempt or leaving the queue (inactivity limit before the first hold); active holds never exceed the cap. | UC07, UC08; M2 |
| UJ5 | Hold and pay: main flow (User) | The user picks 1 to 6 contiguous seats, assigns each to the buyer or to a linked friend (only linked friends are offered; the server re-checks them) and holds them for 10 min; tickets are issued in the beneficiaries' names only after the payment SUCCEEDED; no seat is sold twice; repeating a request with the same key creates no second hold or charge. | UC09 to UC11, UC13; M2, M3, M5, M6 |
| UJ6 | Uncertain payment (User) | When the payment does not answer the user sees PAYMENT_UNCERTAIN (never success before PAID) and the outcome is resolved within 120 s: PAID, failed, or expired with seats released. | UC11, UC12, UC22; M12 |
| UJ7 | Last seats contention (User) | When several users hold the same last block of N (1 to 6) contiguous seats at once, only one wins and the others get a clear 409 with nothing held; if fewer than N contiguous seats remain, only a block of that size can be sold; a client that lost the response recovers its hold. | UC09; M5, M6 |
| UJ8 | Hold expiry (User) | Without payment the seats are free again within 15 s after the 10 min, or at once if the user cancels the hold; after 3 failed attempts (expiry, declined payment or cancellation by the user) the user returns to the back of the queue; if the holding step degrades the seats are released and the attempt does not count. | UC15, UC21; M8 |
| UJ9 | Cancel a ticket (User, holder) | The holder cancels up to 48 h before the event; the seat returns to inventory; the payer gets a simulated refund; anyone else gets 404. | UC14; M11 |
| UJ10 | Administer an event (Manager) | In the manager web interface only own events are listed; the manager can pause and resume the sale (pausing until 48 h before the event), change prices while paused and see sales totals; cannot close a sale; an ordinary user is rejected with 403 and another manager gets 404. | UC16 to UC18, UC20; M11 |
| UJ11 | Cancel an event (Manager) | The manager cancels an own event: the queue closes, holds are released and every sold ticket is cancelled with a full simulated refund to its payer; browsing shows the event as cancelled. | UC19; M11 |

### 1.5 Volume, load and resource assumptions

Data volumes (the demonstration dataset is created by the seed script; figures marked as proposed are to be confirmed after a smoke test).

| Item | Real-world context (reference) | Demonstration environment (verifiable) |
| --- | --- | --- |
| Cities, venues, events | 3 cities, 9 venues, several events per month | 3 cities, 9 venues, 18 events (2 per venue; proposed) |
| Seats | 26,000 per city and event round (20,000 + 5,000 + 1,000) | about 156,000 seat rows (2 rounds × 3 cities × 26,000) |
| Registered users | 100,000 or more (5 × the largest venue) | 5,000 test users with pre-generated JWTs |
| Tickets sold per event | up to the venue capacity (20,000 for class A) | up to the capacity of the event under test |

Workload (normal and peak). Real-world figures are derived references and are not verified; the right column is what the demonstration measures.

| Aspect | Real-world context (reference) | Demonstration environment (verifiable) |
| --- | --- | --- |
| Users at sale opening (class A event) | 5 × capacity = 100,000 users try; the queue accepts 3 × capacity = 60,000 and the rest see "queue full" | 5,000 virtual users (Locust); queue cap 3 × the capacity of the event under test. Peak load and E1 use a class B event (5,000 seats); the "queue full" and sell-out tests use a class C event (1,000 seats, cap 3,000) |
| Normal load | not estimated: demand is dominated by openings | 200 browsing users, 50 availability req/s, 2 reservation attempts/min |
| Peak availability queries (catalog-service) | about 20,000 req/s (100,000 users polling every 5 s) | 1,000 req/s (5,000 users, 5 s on average), in the browsing phase |
| Peak queue polling (queue-service) | about 12,000 req/s (60,000 users in the queue, 5 s on average, adaptive interval of 2 to 10 s) | about 1,000 req/s (5,000 users, 5 s on average), in the queue phase after browsing |
| Peak reservation attempts (POST /v1/holds) | limited by the admission rate and the cap | 80 attempts/s offered; at most 50 admitted/s and a cap of 1,000 admitted users (proposed: 50/s × about 15 s of waiting by a virtual user, with margin) |
| Peak payments | a class A event can sell out in minutes | 25 payment attempts/s on the single payment-service instance (about 17 approved and 8 declined) |
| Contention on the last seats | thousands of simultaneous requests | 200 simultaneous requests for the same block of 6 seats: exactly one wins; and 200 requests for random blocks of 1 to 6 seats over 10 free seats: no overlap and at most 10 sold (E1) |
| Availability queries : confirmations | ≥ 100 : 1 | ≥ 100 : 1 in normal load; ≥ 40 : 1 at peak (1,000 : 25) |
| Peak logins | about 100,000 users log in during the minutes before opening; this load falls only on auth-service | not part of the peak: test tokens are generated in advance by the seed; login is measured separately (M20) |
| Deployment resources | Several Docker hosts: the platform stack always on (front door, auth, profile, queue, payment) plus one event stack per event on its own hosts, deployed before the sale | One Linux host (physical or virtual) running the platform and event stacks with Docker Compose v2; minimum requirements in the table below; load generator on a second machine if possible |

The peak runs in phases: first about 1,000 catalogue queries per second (browsing), then about 1,000 queue polls per second, with up to 80 reservation attempts per second offered. The load generator runs on another machine when possible; if it shares the host it is limited with a CPU quota and this is stated with the results. Demonstration results are not extrapolated to the real load: the document only claims what is measured there.

#### Capacity provisioning per event (real context)

Capacity is planned from the size of each event and set up before the sale; the demonstration environment does not reproduce this provisioning (see the table above for what is verified). Figures marked (proposed) are to be calibrated.

| Aspect | Rule |
| --- | --- |
| Front door | One domain. Traefik (edge proxy), the API gateway and 2 to 4 instances of catalog-service show, filter and route; they must carry all browsing traffic from a cache. Purchase calls are forwarded by event id to the event's stack; no purchase logic runs in the front door. |
| Platform services (always on) | auth-service, profile-service, payment-service (shared, so refunds work after an event stack is gone), rabbitmq, and 2 to 4 queue hosts holding the queue ("you are number 534,000"). Entries are capped at 3 × the event capacity; beyond that a static "queue is full, try again in a few minutes" page is served. |
| Event stack, planned | Each event gets its own stack (a Docker Compose project) on one or more dedicated hosts before the sale (proposed: one host per 10,000 seats, so 2 for 20,000, deployed and health-checked 60 min before opening). It runs reservation-service instances and the event's own reservation database (seats, claims, holds, orders and tickets with the user id), so events do not compete with each other. |
| Event stack, reactive margin | If p95 of POST /v1/holds exceeds its target or CPU stays above 70 % for 2 min, one more instance is added, up to 2 × the planned number (proposed). Booting takes minutes, so this only covers the margin left by the plan. |
| Settling the event | When active holds stay below 20 % of the cap for 15 min the peak is over: admissions for the event pause, open holds close, the event database is copied into the common reservation database, the route moves to the shared reservation-service and the event stack is stopped. The sale goes on at low load (cancellations return seats). The short pause is an accepted cost. |
| Tickets | A ticket is created in the event database with the user id and is never lost. Each ticket.issued and ticket.cancelled event also updates a per-user table in the common database, so "my tickets" does not query every event database. |
| What does not scale | Each event has one reservation database instance, protected by the queue and the cap of admitted users. Adding event hosts scales the stateless services only. Consolidation, the per-user tickets table and the deployment of event stacks on their own hosts describe the real context and are not implemented in the demonstration. |

#### Minimum host requirements (demonstration)

The project can run on any server that meets these requirements; no particular machine is assumed. Images are built for linux/amd64 and linux/arm64.

| Resource | Minimum (functional run, one instance per service) | Recommended (experiments with replicas and load) |
| --- | --- | --- |
| Operating system | 64-bit Linux (Ubuntu 22.04 LTS or later), physical or virtual | Same |
| Software | Docker Engine 24 or later with Compose v2; git | Same, plus Python 3 and Locust on the load machine |
| CPU | 4 vCPU | 8 vCPU |
| Memory | 8 GB RAM | 16 GB RAM |
| Disk | 40 GB free (images, volumes, logs) | 100 GB SSD |
| Network | Port 443 free on the host; outbound access to pull images | A second machine on the same network for the load generator |

Each container has a memory limit (section 2.4); the minimum is checked with a smoke test and corrected if needed.

### 1.6 Measurable targets

Real-context targets are end-to-end through the Internet; demonstration targets are measured at the host entry point (Traefik) and therefore exclude network latency. Values marked (proposed) are to be adjusted after a smoke test, recording the difference.

| ID | Indicator | Real-context target | Verifiable demo target | Experiment |
| --- | --- | --- | --- | --- |
| M1 | p95 latency of an availability query | ≤ 300 ms | ≤ 250 ms at 1,000 req/s | E2 |
| M2 | p95 latency of reserving seats (POST /v1/holds), 409 answers included (proposed) | ≤ 800 ms | ≤ 600 ms at up to 50 admitted holds/s | E2 |
| M3 | p95 latency of checkout, including the simulated payment (random delay of 100 to 500 ms; approved and declined count) | ≤ 4 s | ≤ 3 s at 25 payments/s | E2 |
| M4 | 5xx error rate on availability queries during peak | \< 0.5 % | \< 0.5 % | E2 |
| M5 | Overbooking: seats sold more than once, or people with more than one ticket for an event; confirmed seats above capacity | 0 | 0 | E1 |
| M6 | Duplicate effect (hold or charge) on retries with the same key | 0 | 0 | E1, E3 |
| M7 | Age of the availability shown (p99) | ≤ 5 s | ≤ 5 s | E7 |
| M8 | Time to free the seats after a reservation expires | ≤ 15 s | ≤ 15 s (with a shortened hold) | E6 |
| M9 | Recovery after a container crash (loss of the whole host is not covered) | ≤ 30 s | ≤ 30 s until ready | E3 |
| M10 | Availability queries answered while the purchase path is down (event stack stopped, and payment stopped separately) | ≥ 99 % | ≥ 99 % | E3 |
| M11 | Unauthorised attempts rejected (other user's ticket or hold, another manager's event, management calls by an ordinary account; tokens issued by auth, forged tokens are out of scope, 4.5) | 100 % | 100 % | E4 |
| M12 | Uncertain payment resolved, never shown as success before PAID | ≤ 120 s | ≤ 120 s | E3 |
| M13 | 5xx errors caused by an update or rollback of one service | 0 | 0 | E5 |
| M14 | p95 latency of joining the queue and of checking its status (proposed) | ≤ 200 ms | ≤ 200 ms at about 1,000 polls/s | E2 |
| M15 | Admission control: admitted users per second above the configured rate, and active holds above the cap; "queue full" page answered at p95 (proposed) | 0 violations; ≤ 200 ms | 0 violations; ≤ 200 ms | E1, E2 |
| M16 | 5xx rate on holding seats and checkout during peak, not counting 409 and declined payments (proposed) | \< 1 % | \< 1 % | E2 |
| M17 | Sell-out: with more demand than seats, seats sold = capacity and no seat is left HELD after the holds expire | 100 % of capacity | 100 % of capacity | E1 |
| M18 | Event stack ready on its hosts before sale opening (proposed) | ≤ 10 min after creation | not verified in the demonstration | — |
| M19 | Pause of admissions while an event is settled (copied to the common database) (proposed) | ≤ 60 s | not verified in the demonstration | — |
| M20 | p95 latency of login (auth-service, Argon2id hashing) (proposed) | ≤ 500 ms | ≤ 500 ms at 20 logins/s | E2 |

Loss of the whole host is not tolerated: recovery is a manual restore of the daily pg_dump (data loss up to 24 h). It is verified with a restore test, not with a numeric target.

### 1.7 Mandatory brief constraints and the design response

| Constraint | Design response |
| --- | --- |
| Opening reservations triggers a concentrated influx; availability queries are more frequent than confirmations | A virtual queue (capped at 3 × the event capacity, with an admission pass and a rate and cap on admitted users) limits entry to the purchase path (ADR-03). Browsing goes through a front door (Traefik, the API gateway and catalog-service, 2 to 4 instances) that serves availability from a Redis copy fed by events, at most 5 s old (ADR-04), and scales apart from the purchase path (E2). In the real context each event gets its own event stack and reservation database on dedicated hosts before the sale, with a reactive margin (1.5). |
| Several users simultaneously request the last available resource; a lost response may cause a client to retry | The user chooses concrete seats and the allocation is one atomic UPDATE over exactly those seats (WHERE status = 'FREE'), all or nothing (invariants I1 to I3): exactly one request wins and the others receive 409 with nothing held. POST /v1/holds and checkout carry an Idempotency-Key, checked before the admission pass: a repeated request replays the original response and has no second effect (M6). A client that lost the response can also read it back with GET /v1/holds?status=active (S3). |
| A component becomes slow or unavailable during a reservation; browsing must maintain the service level | Payment slow: timeouts, bounded retries and a circuit breaker between reservation and payment; an uncertain payment becomes PAYMENT_UNCERTAIN and is reconciled (S2). Event stack (reservation) down: purchase calls answer 503 at once while browsing continues (S4, M10). Queue down: nobody can start a purchase, browsing continues; this is an accepted limit of the first version (a single Redis instance for the queue). catalog-service has no synchronous dependency on reservation, payment, auth or profile and serves from redis-cache and catalog_db; the service level of browsing is defined by M1, M4 and M10. |

#### Open items

- Seed data (friends per user, share of holds that reach payment, events and prices) is defined with the seed script and added later.

## 2. Architecture views

The platform is split into 6 independently deployable business services (catalog, auth, profile, queue, reservation and payment), above the minimum of three required by the brief. Each service owns its data store, and a RabbitMQ broker carries asynchronous events. psp-sim simulates an external system; databases, Redis, Traefik, the API gateway, the broker and the web-client (static files of the web interfaces) are infrastructure, not business services.

### 2.1 System context

![Figure 3](images/figure-03.png)

*Figure 3. System context: actors, external systems and the external trust boundaries (TB1, TB4). The internal structure is in 2.2 (services) and 2.4 (deployment).*

TicketGuard is reached through a single HTTPS domain. The payment gateway is the only external system in operation; email is not modelled and its messages are written to a log. The operator has local access only.

| Entity | Type | Interaction | Trust boundary |
| --- | --- | --- | --- |
| Visitor | Person | Browses the catalogue over HTTPS without credentials | Untrusted |
| User | Person | Queue, reservation, payment, friends, tickets and profile, with a session token | Untrusted, authenticated |
| Manager | Person | Own events: pause, prices, cancellation and sales totals, with a session token and role | Untrusted, authenticated and authorised by role |
| Operator | Person | Reads metrics and logs (local access only, not published) | Trusted, local access only |

Scope, assumptions and measurable requirements of the context are in 1.4 (delivered scope and journeys), 1.8 (assumptions) and 1.6 (targets).

### 2.2 Service decomposition

![Figure 4](images/figure-04.png)

*Figure 4. Service decomposition: 6 business services, the store each one owns (cylinders), the broker and the two stacks; psp-sim is a simulated external system, not a business service.*

Public traffic enters only through Traefik (TLS, per-IP rate limiting, balancing, static files), which passes API calls to the API gateway (per-account rate limiting, routing by path and event id); neither has business logic, and each service reads the user and role from the session token (signature not verified in the demonstration, 4.5); payment-service has no public route and is called only by reservation-service. The only synchronous dependencies are reservation → payment and payment → psp-sim; everything else travels as events. auth-service publishes user.registered; profile-service consumes it and publishes friendship events.

| Service | Business responsibility | Owned data | Provided interfaces | Consumes | Publishes |
| --- | --- | --- | --- | --- | --- |
| catalog-service | Cities, venues, events, prices and the availability read view | catalog_db; redis-cache | Public browsing; manager administration of own events (pause and resume, prices, cancel) | Events: availability.changed, availability.snapshot | event.published (with the owner), event.status_changed |
| auth-service | Accounts, credentials, email verification, token issuing | auth_db | Register, login, token refresh, password recovery | — | user.registered |
| profile-service | Personal data (name, phone, city) and friends | profile_db | Profile view and edit, friends | Event: user.registered | friendship.created, friendship.removed |
| queue-service | Virtual queue and admission pass | redis-queue (AOF) | Join, check position, leave | Events: event.published, event.status_changed, hold.closed (with reason: paid, failed attempt) | — |
| reservation-service | Per-seat inventory, temporary reservations, orders, tickets and cancellation | reservation_db | Hold chosen seats with beneficiaries, checkout, order status, tickets, ticket cancellation, manager sales totals | Sync: payment-service (charge, query, refund). Events: event.published, event.status_changed (cancels tickets), payment.completed, friendship.created, friendship.removed | availability.changed, availability.snapshot, hold.closed, ticket.issued, ticket.cancelled |
| payment-service | Simulated charges and refunds with idempotency | payment_db | Create, query and refund a payment (internal only) | Sync: psp-sim (HTTP adapter). Event: ticket.cancelled | payment.completed |

#### Boundary justification

| Service | Why it is a separate service | What scales or fails independently |
| --- | --- | --- |
| catalog-service | Read-heavy workload (queries outnumber confirmations at least 30 to 1 at peak) over data that changes rarely. | Scales to 4 instances without touching the inventory; if it fails, purchases in progress continue. |
| auth-service | Credentials and the token key are the most sensitive data; Argon2id hashing is CPU-heavy and logins peak in the minutes before an opening (about 100,000 in the real context). | Scales apart from profile for the login peak; the token is read locally by each service (signature not verified in the demonstration, 4.5), so purchases never call auth. |
| profile-service | Personal data and friendships change often and carry little load; separating them keeps auth small and stable. | Not on the purchase path: reservation keeps a local copy of friendships fed by events, so profile can be down during a sale. |
| queue-service | Admission control has a different data model (Redis sorted set) and a different load shape (polling by every waiting user). It protects the reservation database. | Absorbs the opening surge; if Redis state is lost users re-enter the queue (ADR-03). |
| reservation-service | It owns the allocation invariant. Inventory, reservations, orders and tickets of an event live in one database (the event's own during the peak, the common one afterwards) so that the confirmation is one local transaction, avoiding a distributed transaction (ADR-01, ADR-06). Accepted cost: it is the largest service. | Runs in the event stack (2 instances); each event has its own database, so the hot spot of an opening is isolated from other events and from the platform, and the confirmation stays one local transaction. |
| payment-service | External integration with its own failure modes (slow, unavailable, duplicate charges); idempotency and refunds belong in one place; no public route. | Its failure is contained by timeouts, retries and a circuit breaker; a real gateway could replace the adapter. |

Data ownership: every data item has a single writing service. The catalogue does not write availability: it receives it by event and keeps it as a disposable copy. Venues and layouts are reference data owned by catalog-service; on publishing an event it sends the layout, its owner inside event.published, so reservation-service never calls the catalogue. reservation-service also owns the reservation attempt counter.

| Data item | Owner (writes) | Copy elsewhere | Store |
| --- | --- | --- | --- |
| Account, credentials, token key | auth | Token claims only (read locally) | auth_db |
| Personal data (name, phone, city) | profile | Email copy from user.registered, used for friend requests | profile_db |
| Friendship and pending invitations (email, sender, expiry 7 days) | profile | friend_links (with the link date) in reservation, fed by friendship events | profile_db; reservation_db |
| Cities, venues, events, zones, prices, sale status and event owner | catalog | Layout and owner in reservation, from event.published | catalog_db |
| Availability per zone and seat map | reservation (seat state) | Disposable copy in catalog, at most 5 s old | reservation_db; redis-cache |
| Queue entry and admission pass | queue | None | redis-queue (AOF) |
| Seats, holds, claims (one per person and event), attempts, orders, tickets | reservation | Tickets by user in the common database (real context) | reservation_db |
| Payments and refunds | payment | Order status in reservation, from payment.completed | payment_db |

No storage is physically shared: each service has its own PostgreSQL or Redis container with its own credentials, and each service runs its own migrations. During the peak the reservation database of an event runs inside the event stack; settled events move to the common reservation database (real context). The cost is about 0.4 GB more memory than one shared server, within the minimum requirements of 1.5.

### 2.3 Business consistency

**Operation that definitively allocates the resource:** the confirmation transaction in reservation-service. It runs when a successful payment is received and moves the seats from HELD to SOLD, issues the tickets and marks the reservation CONFIRMED, all in a single transaction.

| ID | Invariant | Mechanism |
| --- | --- | --- |
| I1 | A seat has a single state (FREE, HELD, SOLD) and, if SOLD, exactly one active ticket | PK (event_id, seat_id); UPDATE ... WHERE status='FREE' checking affected rows; partial unique index on the active ticket per (event_id, seat_id) |
| I2 | Each person has at most 1 seat per event (held or sold) | claims table with PK (event_id, user_id): inserted in the same atomic statement that holds the seats and deleted when the hold is released or the ticket is cancelled (the person can then buy again); a sold ticket keeps its claim |
| I3 | Each buyer has at most 1 reservation per event that is active, paying or confirmed | Partial unique index (event_id, buyer_id) over reservations in ACTIVE, PAYING or CONFIRMED |
| I4 | One payment confirms only once | Idempotency key order_id and a processed_messages table for the consumer |
| I5 | A reservation leaves ACTIVE or PAYING exactly once, whichever of confirmation, expiry, user cancellation, declined payment or event cancellation comes first | Conditional UPDATE on the reservation status; a payment that arrives after expiry is refunded (S2) |

Repeated requests: POST /v1/holds, checkout and the internal charge carry an Idempotency-Key; the same key and body replay the original response and have no second business effect. The key is checked before the admission pass, so a retry after a lost response is not rejected for reusing the pass (S3). A different key from the same buyer hits the unique index of I3 and returns the existing reservation.

Settling an event (1.5) runs with the admissions of that event paused and its holds closed, and the keys are scoped by event, so copying its rows into the common database crosses no invariant.

State machines:

| Entity | Allowed transitions |
| --- | --- |
| Seat | FREE → HELD → SOLD; HELD → FREE (reservation expiry or cancellation); SOLD → FREE (ticket cancellation) |
| Reservation | ACTIVE → PAYING → CONFIRMED; ACTIVE → EXPIRED; ACTIVE → CANCELLED (user cancels or the event is cancelled); PAYING → PAYMENT_DECLINED (seats released, one failed attempt), EXPIRED or CANCELLED (event cancelled) |
| Order | PENDING_PAYMENT → PAID; PENDING_PAYMENT → PAYMENT_FAILED or EXPIRED_UNPAID; PENDING_PAYMENT → PAYMENT_UNCERTAIN → PAID, PAYMENT_FAILED or EXPIRED_UNPAID |
| Payment | PENDING → SUCCEEDED or FAILED; SUCCEEDED → REFUNDED (cancellation or late payment on an expired order) |
| Ticket | ISSUED → CANCELLED (the holder cancels inside the window, or the manager cancels the event) |
| Event sale status | DRAFT → ON_SALE ⇄ PAUSED (pausing until 48 h before the event); DRAFT, ON_SALE or PAUSED → CANCELLED (manager); ON_SALE or PAUSED → CLOSED (automatic, only when the event takes place). Sold out is not a status: it is derived from availability, because cancellations can return seats |
| Queue entry | WAITING → ADMITTED; WAITING → LEFT; ADMITTED → EXPIRED (no hold within the inactivity limit); ADMITTED → DONE (paid, third failed attempt or left) |
| Attempts (R10) | attempts per (event, user) and admission: each hold that fails because of the user (expired, declined payment, cancelled by the user) adds 1, platform failures do not; at 3 the user returns to the back of the queue |

### 2.4 Deployment

The demonstration runs on one Linux host (physical or virtual, minimum requirements in 1.5) with Docker Engine and Compose v2. Each business service has its own image and runs in its own containers; replicas are several containers of the same image. Two Compose projects (stacks) are used: platform (front door, browsing, auth, profile, queue, payment, broker and observability) and event (the event gateway, reservation-service and the reservation database of the event). The event stack stands for the stack deployed on dedicated hosts per event in the real context (1.5). Networks: edge (traefik, api-gateway, web-client), app (the platform services), one private data network per service shared only with its own store (TB3), event (inside the event stack) and link (TB5), the only network shared by both stacks, attached only to api-gateway, the event gateway, reservation-service, payment-service, rabbitmq and prometheus. Entry point: only Traefik publishes a port (443; 80 redirects to it) and one domain is used; Traefik passes API calls to the API gateway, which applies per-account limits and forwards purchase calls through the link network to the event gateway by event id (X-Event-ID header; the route matches path and header). Grafana listens on 127.0.0.1 only. No store or broker port is published. Persistent storage: a volume for each PostgreSQL container, redis-queue (AOF), rabbitmq, the Traefik certificates and the observability stack; redis-cache is disposable.

![Figure 5](images/figure-05.png)

*Figure 5. Deployment view: one host, the platform and event stacks, containers and instances, networks, entry point, stores and trust boundaries TB1 to TB5.*

Instances are shown as normal count; the experiments vary catalog-service (1, 2, 4) and reservation-service (1, 2). Cylinders are stores, each reached only by its owner through its private data network.

| Container (stack) | Instances (normal / experiment) | Networks | Persistence | Memory limit (proposed) | Notes |
| --- | --- | --- | --- | --- | --- |
| traefik (platform) | 1 | edge | Certificates in a volume | 128 MB | Only published port; TLS, per-IP rate limiting, balancing of the API gateway instances, static files |
| api-gateway (platform) | 2 | edge, app, link | Configuration files | 128 MB each | Traefik; per-account limits keyed on the Authorization header, routing by path and event id |
| web-client (platform) | 1 | edge | — | 64 MB | Static files of the user and manager web interfaces (nginx) |
| catalog-service (platform) | 2 / 1, 2, 4 | app, catalog data | — | 256 MB each | Stateless; scaled with --scale |
| queue-service (platform) | 1 | app, queue data | — | 256 MB | State in redis-queue |
| auth-service (platform) | 1 | app, auth data | — | 384 MB | Argon2id hashing needs memory per login |
| profile-service (platform) | 1 | app, profile data | — | 256 MB |  |
| payment-service (platform) | 1 | app, payment data, link | — | 256 MB | No public route; called by reservation over link |
| psp-sim (platform) | 1 | app | — | 128 MB | External payment gateway simulator with injectable faults |
| catalog_db, auth_db, profile_db, payment_db (platform) | 1 each | own data network | Volume each | 256 MB each | PostgreSQL 16, one container per service |
| redis-cache (platform) | 1 | catalog data | None (disposable cache) | 128 MB | Availability per zone and seat map |
| redis-queue (platform) | 1 | queue data | AOF in a volume | 256 MB | Virtual queue |
| rabbitmq (platform) | 1 | app, link | Volume | 512 MB | Durable queues, publisher confirms |
| prometheus, grafana, loki, log collector (platform) | 1 each | app, link | Volume | 512, 256, 512, 128 MB | Collector is Promtail; Grafana bound to 127.0.0.1 |
| event gateway (event) | 1 | event, link | — | 128 MB | Traefik; receives the routed purchase calls and balances the reservation instances |
| reservation-service (event) | 2 / 1, 2 | event, link | — | 384 MB each | Stateless; consistency lives in the database |
| reservation_db (event) | 1 | event | Volume | 1 GB | PostgreSQL 16; reservation_db of the event |

Memory limits add up to about 7.5 GB with the normal instance counts; they are caps, and the expected use is about 4 GB. Both are checked with docker stats in a smoke test before the experiments (section 4). No CPU limit is set unless the smoke test shows contention. Routing and deployment: the route from the API gateway to the event stack is a static rule in the demonstration; in the real context the deployment script adds it when it deploys the event stack on its hosts, and the link network becomes a private link between hosts. Each stack has its own Compose file and start script. If the event stack cannot reach the broker, reservation keeps working with its own database and its outbox accumulates the events, which are published when the broker is reachable again.

Trust boundaries:

| ID | Boundary | Control |
| --- | --- | --- |
| TB1 | Internet → Traefik | TLS, rate limiting per IP, maximum request size |
| TB2 | Traefik → API gateway → services | The API gateway limits per account and routes; each service reads the user and role from the token itself. Signature verification is bypassed in the demonstration (simulated accounts, 4.5) |
| TB3 | Service → its own store | A private data network per service and per-service credentials: a service cannot reach another service's store |
| TB4 | payment-service → psp-sim | Explicit contract and an adapter with a timeout |
| TB5 | platform stack ↔ event stack | The link network, attached only to api-gateway, the event gateway, reservation, payment, rabbitmq and prometheus; user token and service token read again |

Tolerance limit: a process restart is covered by the restart: unless-stopped policy and the health checks. Stopping the event stack stops purchases while browsing continues (M10). Loss of the whole host is not tolerated: it is a total outage. Recovery is done by restoring the PostgreSQL backups (daily pg_dump to an external volume) and reinitialising Redis. This is documented as a limitation.

### 2.5 Interaction sequences

Six sequences: the main successful flow (S1), two degraded scenarios (S2 payment slow or down, S4 purchase path down while users browse), the last-seat contention with a lost response (S3), a declined payment with three attempts (S5) and the cancellation of an event by its manager (S6). All client calls go through Traefik and the API gateway, which are not drawn. Each diagram is followed by a table with the calls, resulting states, timeouts and client-visible outcomes.

#### S1. Successful flow: from browsing to tickets

![Figure 6](images/figure-06.png)

*Figure 6. S1: successful flow, with timeouts per call.*

Solid arrows are synchronous calls, dashed arrows are responses or asynchronous events. The confirmation runs when the synchronous SUCCEEDED response or the payment.completed event arrives, whichever comes first; the second is discarded by the idempotency check (I4).

| Step | From → To | Call | Resulting state | Timeout |
| --- | --- | --- | --- | --- |
| 1 | Visitor → catalog | GET /v1/events?city=... and GET /v1/events/{id}/availability | Read from cache | 2 s |
| 2 | User → auth | POST /v1/auth/login | Access token (15 min) | 2 s |
| 3 | User → queue | POST /v1/queues/{eventId}/entries | Entry WAITING, estimated position | 2 s |
| 4 | User → queue | GET /v1/queues/{eventId}/entries/{id} (polled at the interval poll_after, 2 to 10 s) | ADMITTED with the admission pass (valid until payment or the third failed attempt) | 2 s |
| 5 | User → reservation | POST /v1/holds with X-Event-ID, Idempotency-Key, X-Admission-Pass, seat_ids and beneficiaries (the pass is checked) | All chosen seats HELD or none; reservation ACTIVE with expires_at = now + 10 min | 3 s |
| 6 | reservation (local) | Check of each beneficiary against friend_links (inside step 5, before any seat is claimed) | Beneficiaries valid; claims inserted with the seats; otherwise 422 | — |
| 7 | User → reservation | POST /v1/holds/{id}/checkout | Reservation PAYING; order PENDING_PAYMENT | 5 s |
| 8 | reservation → payment | POST /internal/v1/payments with Idempotency-Key = order_id; payment charges psp-sim | Payment PENDING → SUCCEEDED (approved by psp-sim) | 1.4 s per attempt |
| 9 | payment → rabbitmq | Event payment.completed (outbox) | — | — |
| 10 | reservation | Confirmation transaction (on the response or the event) | Seats SOLD; tickets issued; reservation CONFIRMED; order PAID | — |
| 11 | reservation → rabbitmq | Events availability.changed and hold.closed | Catalogue updates its cache; the queue frees the slot | — |
| 12 | User → reservation | GET /v1/orders/{id} and GET /v1/tickets | Order PAID; tickets visible to each holder | 3 s |

#### S2. Degraded: slow or unavailable payment during checkout (uncertain outcome)

![Figure 7](images/figure-07.png)

*Figure 7. S2: payment does not answer; the order becomes PAYMENT_UNCERTAIN and is resolved by polling and reconciliation.*

Worst case before the 202 answer: 3 attempts × 1.4 s plus waits of 200 ms and 400 ms = 4.8 s, inside the 5 s checkout timeout. The client never sees success before the order is PAID.

| Step | What happens | State | What the client sees |
| --- | --- | --- | --- |
| 1 | The user checks out; the reservation moves to PAYING and its expiry is extended by at most 120 s | Reservation PAYING | — |
| 2 | payment does not answer within 1.4 s (its own call to psp-sim times out at 1 s); reservation retries up to 2 times (200 ms and 400 ms) with the same Idempotency-Key. A declined charge is not uncertain: psp-sim answers it quickly and the flow goes to S5 | No change | Waiting |
| 3 | Retries are exhausted; the circuit breaker counts the failure | Order PAYMENT_UNCERTAIN; seats stay HELD | 202 Accepted with status: PAYMENT_UNCERTAIN and retry_after: 5 |
| 4 | The client polls GET /v1/orders/{id} every 5 s | No change | Current state; never "success" before PAID |
| 5 | A reconciler in reservation (every 10 s) queries GET /internal/v1/payments?idempotency_key=... | — | — |
| 6a | The payment turns out SUCCEEDED (or payment.completed arrives) | The confirmation runs; order PAID | Tickets available |
| 6b | The payment turns out FAILED or does not exist | Order PAYMENT_FAILED; reservation PAYMENT_DECLINED; seats released; one failed attempt (R10) | Failed-payment message; can choose seats again or return to the queue after the third attempt |
| 6c | Still no answer when the 120 s run out | Order EXPIRED_UNPAID; seats released | Expiry notice |
| 7 | A successful payment later arrives for an EXPIRED_UNPAID order: reservation detects it and requests an idempotent refund from payment-service (compensation) | Payment SUCCEEDED → REFUNDED | Simulated refund |

#### S3. Last seat with simultaneous requests and a lost response

![Figure 8](images/figure-08.png)

*Figure 8. S3: one winner for the last seat; a retry after a lost response returns the same reservation.*

The losers get a clear 409 immediately. The winner retries with the same Idempotency-Key and receives the original response; the key is checked before the admission pass is evaluated.

| Step | What happens | State | What the client sees |
| --- | --- | --- | --- |
| 1 | N users send POST /v1/holds for the last seat of a zone | Seat FREE | — |
| 2 | Each request runs one atomic UPDATE over the chosen seats (WHERE status='FREE'); all chosen seats or none | One request holds the seat(s); the rest get 0 rows and nothing is held | One 201; the others 409 insufficient_inventory |
| 3 | The winner's 201 response is lost on the network | Reservation ACTIVE | The client does not know the result |
| 4 | The client retries with the same Idempotency-Key (checked before the admission pass) | No change | 201 with the same reservation and header Idempotent-Replayed: true |
| 5 | If the client retries with another key, the unique index of I3 returns the existing active reservation (a confirmed one answers 409 already_has_ticket) | No change | 200 with the existing reservation |
| 6 | If the client never recovers the response, GET /v1/holds?status=active&event_id=... returns its reservation | — | Reservation with a countdown |

#### S4. Degraded: a purchase-path service goes down while users browse

![Figure 9](images/figure-09.png)

*Figure 9. S4: reservation-service is stopped; browsing keeps its service level and the system resynchronises on restart.*

With payment-service down instead, reservations still work and only checkout degrades: attempts fail, the order becomes PAYMENT_UNCERTAIN, and once the breaker is open checkout answers 503 immediately.

| Step | What happens | What the client sees |
| --- | --- | --- |
| 1 | The event stack (reservation-service) is stopped; or payment-service; or queue-service | — |
| 2 | catalog-service has no synchronous dependency on reservations, payment, auth or profile: it keeps serving from redis-cache and catalog_db | Browsing keeps its service level (M10) |
| 3 | The normal age of availability is at most 5 s (M7). If availability_as_of exceeds 30 s, the catalogue sets stale: true | Availability is shown as "approximate" |
| 4 | With reservation down the event gateway has no healthy backend and answers 503 service_unavailable with Retry-After: 10; with payment down, the open breaker returns 503 instantly at checkout | A clear message and a retry |
| 5 | Docker restarts the container; once ready, reservation publishes a full availability snapshot to resynchronise the catalogue | Availability up to date within 30 s of restart |
| 6 | If the service returns after reservations expired, the expiry sweeper releases them within 15 s | The seats return to inventory |
| 7 | With queue-service down nobody can join or poll the queue (503) and no purchase can start; browsing continues. This is an accepted limit of the first version (single Redis for the queue) | Clear message, retry later |

#### S5. Declined payment and three attempts

![Figure 10](images/figure-10.png)

*Figure 10. S5: the simulator declines the charge; the hold ends, the attempt counts and after the third one the user returns to the back of the queue.*

A declined charge is a normal, quick answer (about 30 % of charges in the simulation) and is different from an uncertain outcome (S2). Each declined payment releases the seats and counts as one failed attempt (R10).

| Step | What happens | State | What the client sees |
| --- | --- | --- | --- |
| 1 | The user holds seats and checks out (as S1 steps 5 to 7) | Hold ACTIVE, then PAYING | — |
| 2 | payment charges psp-sim, which declines the charge | Payment FAILED | — |
| 3 | reservation closes the hold and counts the attempt | Order PAYMENT_FAILED; hold PAYMENT_DECLINED; seats FREE; attempts 1 | payment_declined with the attempts left (2) |
| 4 | The user chooses seats again with the same pass (attempts 2 and 3 repeat steps 1 to 3) | New hold ACTIVE | Seat map again |
| 5 | On the third failed attempt reservation publishes hold.closed with the reason attempts exhausted; queue-service ends the pass | Attempts 3; pass ended | payment_declined, no attempts left |
| 6 | The user joins the queue again | Queue entry WAITING at the back | New position |

#### S6. Cancellation of an event by its manager (100 % refund)

![Figure 11](images/figure-11.png)

*Figure 11. S6: the manager cancels an event; the queue closes, holds are released and every sold ticket is cancelled and refunded.*

Refunds run through events, one per ticket and idempotent, so a repeated message refunds nothing twice (I4).

| Step | What happens | State | What the client sees |
| --- | --- | --- | --- |
| 1 | The owner manager cancels the event; another manager gets 404 and an ordinary user 403 | Event CANCELLED; event.status_changed published | Event shown as cancelled |
| 2 | queue-service closes the queue and ends every pass | Queue closed | Users in the queue are told the event is cancelled |
| 3 | reservation cancels the active holds and releases their seats, and cancels every sold ticket | Holds CANCELLED; tickets CANCELLED; hold.closed and ticket.cancelled published | — |
| 4 | payment refunds each payer in full, idempotent per ticket (simulated) | Payment SUCCEEDED → REFUNDED | Ticket shown as cancelled and refunded |
| 5 | reservation publishes availability.changed and the catalogue updates its copy | Catalogue cache updated within 5 s | Availability no longer offered |

## 3. API and message contracts

All public and internal APIs are HTTP/JSON and are specified in OpenAPI 3.1 (contracts/openapi/ticketguard-v1.yaml, attached to this submission). Messaging uses a RabbitMQ topic exchange with versioned JSON envelopes. The user and manager web interfaces use the same public APIs; there is no private API for them.

### 3.1 Common conventions

| Topic | Convention |
| --- | --- |
| Versioning | /v1 path prefix. Compatible changes are additive (new optional fields). An incompatible change requires /v2 coexisting with /v1. Events carry schema_version. |
| Format | UTF-8 JSON; ISO 8601 dates in UTC; UUID v4 identifiers; amounts as integers in the minor unit (amount_minor) with currency (MXN). |
| Authentication | Authorization: Bearer \<JWT> issued by auth-service with user id, role and expiry. In the demonstration the signature is not verified (simulated accounts, 4.5); in the real context it is signed with RS256. Internal routes (/internal/...) require a service token with its own aud and scope. |
| Correlation | X-Request-ID (generated in the API gateway if missing) is propagated in every call and event as correlation_id. |
| Routing by event | Purchase calls (/v1/holds, /v1/orders and the operations on one ticket) carry an X-Event-ID header so that the API gateway can route them to the stack of that event; reservation-service rejects a body or path event that differs from the header (422 event_mismatch). Browsing calls do not need it. |
| Admission | POST /v1/holds carries the admission pass in X-Admission-Pass (an opaque value issued by queue-service). |
| Idempotency | Idempotency-Key header (UUID) required on POST /v1/holds, POST /v1/holds/{id}/checkout and POST /internal/v1/payments. Kept for 24 h. Same key and same body: the original response is replayed with Idempotent-Replayed: true. Same key and different body: 422 idempotency_key_reuse. |
| Pagination | Cursor-based: ?limit=20&cursor=... (max 100); the response has items and next_cursor (null at the end). |
| Errors | RFC 9457 (application/problem+json) with type, title, status, code, detail, request_id and, where applicable, retry_after. |
| Limits | 429 too_many_requests with Retry-After; 503 service_unavailable with Retry-After on saturation or an unavailable dependency; 503 queue_full when the queue has reached its cap. |

### 3.2 APIs per service

#### catalog-service (public except /manager)

| Operation | Permission | Description and errors |
| --- | --- | --- |
| GET /v1/cities | Public | Cities. 200. |
| GET /v1/events?city=&venue_class=&from=&to=&limit=&cursor= | Public | Paginated list of events. 400 invalid_parameter. |
| GET /v1/events/{eventId} | Public | Detail with venue, zones, prices and sale status (DRAFT, ON_SALE, PAUSED, CLOSED, CANCELLED). 404 event_not_found. |
| GET /v1/events/{eventId}/availability | Public | Availability per zone: available, as_of, stale. 404. |
| GET /v1/events/{eventId}/zones/{zoneId}/seatmap | Public | Free and not-free seats by row (cached copy, indicative). |
| POST /v1/manager/events | manager | Creates an event for a venue and date; the creator becomes its owner. 403; 404 venue_not_found; 409 venue_date_taken (one event per venue per day); 422. |
| GET /v1/manager/events | manager | Own events only, paginated (feeds the manager web interface). |
| PATCH /v1/manager/events/{eventId}/prices | manager (owner) | Changes zone prices. 403; 404 (also when the event belongs to another manager); 409 sale_not_paused (only in DRAFT or PAUSED); 422. |
| POST /v1/manager/events/{eventId}/pause and /resume | manager (owner) | Pauses or resumes the sale. 200; 404; 409 pause_window_closed (less than 48 h before the event); 409 invalid_transition. |
| POST /v1/manager/events/{eventId}/cancel | manager (owner) | Cancels the event with a 100 % refund. 202 (tickets and refunds are processed by events, S6); 404; 409 already_cancelled. |

#### auth-service

| Operation | Permission | Description and errors |
| --- | --- | --- |
| POST /v1/auth/register | Public | Creates an account (Argon2id). Email verification is assumed successful, so the account is a User at once. Publishes user.registered. 201; 409 email_taken; 422. |
| POST /v1/auth/password-reset | Public | Requests a reset link for an email. Always 202, whether or not the email exists; the link is written to a log. 429. |
| POST /v1/auth/password-reset/confirm | Reset token | Sets a new password. 204; 410 token_expired; 422. |
| POST /v1/auth/login | Public | Returns access_token (15 min) and refresh_token (7 days). 401 invalid_credentials; 429. |
| POST /v1/auth/refresh | Refresh token | Rotates the refresh token. 401. |
| GET /.well-known/jwks.json | Public | Public keys to validate JWTs; published but not used in the demonstration (real context). |
| POST /v1/auth/password | user | Changes the own password (current password required). 204; 401; 422. |

#### profile-service

| Operation | Permission | Description and errors |
| --- | --- | --- |
| GET /v1/profile/me | user | Own profile: name, phone, city and the email copied from auth. 404 while user.registered has not arrived (a moment after registration). |
| PATCH /v1/profile/me | user | Changes name, phone or city. 200; 422. Email and password are changed through auth. |
| GET /v1/friends | user | Own friends with the date of the friendship, paginated. |
| GET /v1/friends/requests | user | Pending requests received. |
| POST /v1/friends/requests | user | Requests a friendship by email. 202 in every case (an invitation email is sent if the person has no account; pending for 7 days); 409 friend_limit_reached (own list, 50); 429 rate limit per sender. |
| POST /v1/friends/requests/{id}:accept | Receiving user | Accepts. 200; 404; 409 friend_limit_reached. Publishes friendship.created. |
| DELETE /v1/friends/{userId} | user | Removes a friendship. 204. Publishes friendship.removed. |

#### queue-service

| Operation | Permission | Description and errors |
| --- | --- | --- |
| POST /v1/queues/{eventId}/entries | user | Joins the queue. 202 with entry_id, position and poll_after; 200 if the user is already in (same entry); 409 queue_not_open; 503 queue_full (3 × capacity) with Retry-After; 429. |
| GET /v1/queues/{eventId}/entries/{entryId} | Entry owner | State WAITING, ADMITTED, EXPIRED, LEFT or DONE, with position and poll_after (seconds). With ADMITTED it includes the admission_pass and the time at which it expires if no hold is made (10 min). 404 if not theirs. |
| DELETE /v1/queues/{eventId}/entries/{entryId} | Owner | Leaves the queue (or gives up the admission). 204. |

#### reservation-service

| Operation | Permission | Description and errors |
| --- | --- | --- |
| POST /v1/holds | user + admission pass | Holds 1 to 6 chosen seats (seats: seat_id and beneficiary_id for each), contiguous in one row, for 10 min; all or nothing. 201 new; 200 the existing active reservation (other key); 403 invalid_admission_pass or admission_not_ready (retry in 1 s); 409 seats_unavailable; 409 already_has_ticket; 409 beneficiary_already_has_ticket; 409 sale_not_open; 422 seats_not_contiguous; 422 invalid_beneficiary (not_friend, friendship_too_recent); 429; 503. |
| GET /v1/holds/{holdId} | Owner | State, expires_at, seats, beneficiaries, total and attempts_left. 404 if not theirs. |
| GET /v1/holds?event_id=&status=active | Owner | Own reservations; lets a client recover the result after a timeout. |
| DELETE /v1/holds/{holdId} | Owner | Cancels the reservation and releases the seats; counts as a failed attempt. 204. |
| POST /v1/holds/{holdId}/checkout | Owner | Starts payment. 200 PAID; 202 PAYMENT_UNCERTAIN; 402 payment_declined with attempts_left (the hold ends and the seats are released); 409 hold_expired; 503 payment_unavailable. |
| GET /v1/orders/{orderId} | Buyer | Order state. 404 if not theirs. |
| GET /v1/tickets?role=holder\|buyer | user | Own tickets as holder or as payer, paginated, across events. |
| GET /v1/tickets/{ticketId} | Holder or payer | Detail. 404 if unrelated to the ticket. |
| POST /v1/tickets/{ticketId}/cancel | Holder only | Cancels up to 48 h before the event; the seat returns to inventory and the payer receives a simulated refund. 200; 409 cancellation_window_closed. |
| GET /v1/manager/events/{eventId}/sales | manager (owner) | Totals per zone: free, held, sold. 404 if the event belongs to another manager. |

#### payment-service (internal only) and psp-sim

| Operation | Permission | Description and errors |
| --- | --- | --- |
| POST /internal/v1/payments | Service, scope payments:write | Creates the charge for an order. 201 new; 200 idempotent repeat. States PENDING, SUCCEEDED, FAILED with failure_code (declined, psp_timeout). |
| GET /internal/v1/payments/{paymentId} | Service | Payment state. |
| GET /internal/v1/payments?idempotency_key= | Service | Resolves uncertain results. 404 if it does not exist. |
| POST /internal/v1/payments/{paymentId}/refunds | Service | Idempotent refund (also fed by ticket.cancelled). |
| POST /psp/charges and POST /psp/admin/faults (psp-sim) | Internal network | Simulated charge: approved (70 %) or declined (30 %) after a random delay (assumed 100 to 500 ms). The admin route sets the delay range, the approval rate and a slow or down mode for the experiments. |

### 3.3 Executable examples

Hold two contiguous seats for the buyer and a friend:

```http
POST /v1/holds HTTP/1.1
Authorization: Bearer <access_token>
X-Event-ID: b3a1f0d2-7c44-4e0a-9a6e-1d2c3b4a5f60
X-Admission-Pass: <pass>
Idempotency-Key: 6f1c2b7e-9d3a-4c55-a1b0-0e2f7b8c9d10
Content-Type: application/json

{
  "event_id": "b3a1f0d2-7c44-4e0a-9a6e-1d2c3b4a5f60",
  "seats": [
    {
      "seat_id": "B1-R05-S12",
      "beneficiary_id": "<buyer id>"
    },
    {
      "seat_id": "B1-R05-S13",
      "beneficiary_id": "11111111-2222-4333-8444-555555555555"
    }
  ]
}
```

Response 201:

```json
{
  "id": "0c9d1e52-3a7b-4f10-8d2e-6b5a4c3d2e1f",
  "status": "ACTIVE",
  "event_id": "b3a1f0d2-7c44-4e0a-9a6e-1d2c3b4a5f60",
  "expires_at": "2026-12-05T20:10:00Z",
  "attempts_left": 3,
  "seats": [
    {
      "seat_id": "B1-R05-S12",
      "beneficiary_id": "<buyer id>"
    },
    {
      "seat_id": "B1-R05-S13",
      "beneficiary_id": "11111111-2222-4333-8444-555555555555"
    }
  ],
  "total": {
    "amount_minor": 240000,
    "currency": "MXN"
  }
}
```

A retry with the same Idempotency-Key returns the same response with Idempotent-Replayed: true and holds nothing new. If another user took one of the chosen seats, nothing is held:

```json
{
  "type": "https://ticketguard.example/errors/seats_unavailable",
  "title": "Seats not available",
  "status": 409,
  "code": "seats_unavailable",
  "detail": "Seat B1-R05-S13 is no longer free.",
  "request_id": "a8f2c1d0-5e6b-4a7c-9d3e-2f1b0c9a8d7e"
}
```

Checkout with an uncertain result, and with a declined payment:

```http
POST /v1/holds/0c9d1e52-3a7b-4f10-8d2e-6b5a4c3d2e1f/checkout HTTP/1.1
X-Event-ID: b3a1f0d2-7c44-4e0a-9a6e-1d2c3b4a5f60
Idempotency-Key: 9b8a7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d

{
  "payment_method": {
    "type": "simulated_card",
    "token": "tok_ok"
  }
}

202:
{
  "order_id": "4d5e6f70-8192-4a3b-b4c5-d6e7f8091a2b",
  "status": "PAYMENT_UNCERTAIN",
  "hold_expires_at": "2026-12-05T20:02:00Z",
  "retry_after": 5
}

402:
{
  "code": "payment_declined",
  "status": 402,
  "detail": "The payment was declined; the seats were released.",
  "attempts_left": 2,
  "request_id": "..."
}
```

### 3.4 Messaging

Exchange ticketguard.events (topic, durable). Common envelope of every message: event_id (UUID), type, schema_version, occurred_at, producer, correlation_id, data.

| Routing key | Producer | Consumers | Key content of data | Notes |
| --- | --- | --- | --- | --- |
| event.published | catalog | reservation, queue | event_id, owner_id, venue_id, zones with rows, seats and price, sale_opens_at, starts_at | reservation creates the seats idempotently and keeps the owner; queue prepares the queue |
| event.status_changed | catalog | queue, reservation | event_id, status (ON_SALE, PAUSED, CANCELLED, CLOSED), sale_opens_at | Opens or pauses the queue and the sale; CANCELLED closes the queue and makes reservation cancel holds and tickets |
| availability.changed | reservation | catalog | event_id, zone_id, available, held, sold, version, as_of | Coalesced per zone every 1 s; version is monotonic and the consumer discards older ones |
| availability.snapshot | reservation | catalog | All zones of an event | At startup and on request, to resynchronise |
| admission.granted | queue | reservation | event_id, user_id, pass_id, inactive_expires_at | reservation keeps an admissions table and checks the pass locally; a hold sent a moment before it arrives answers admission_not_ready |
| admission.ended | queue | reservation | event_id, user_id, pass_id, reason (PAID, ATTEMPTS_EXHAUSTED, LEFT, INACTIVE, EVENT_CANCELLED) | reservation stops accepting that pass |
| hold.closed | reservation | queue | hold_id, event_id, user_id, reason (PAID, EXPIRED, CANCELLED_BY_USER, PAYMENT_DECLINED, EVENT_CANCELLED, PLATFORM_FAILURE), counts_as_attempt, attempts | queue frees the slot; with PAID, or the third failed attempt, it ends the pass and the entry becomes DONE |
| payment.completed | payment | reservation | payment_id, order_id, status, failure_code | Triggers order confirmation or failure |
| ticket.issued | reservation | common tickets view (real context) | ticket_id, event_id, holder_id, payer_id, seat_id | Feeds the per-user tickets table used by GET /v1/tickets |
| ticket.cancelled | reservation | payment, common tickets view | ticket_id, order_id, reason (HOLDER, EVENT_CANCELLED), refund_amount_minor | payment refunds idempotently, one refund per ticket |
| friendship.created, friendship.removed | profile | reservation | user_id, friend_id, since | reservation keeps friend_links and checks beneficiaries locally |
| user.registered | auth | profile | user_id, email, role, registered_at | profile creates an empty profile idempotently and shows pending friend requests addressed to that email |

#### Guarantees

- **Delivery:** at least once. Each producer writes the event to an outbox table in the same transaction as the state change, and a relay publishes it with publisher confirms every 200 ms. If the broker cannot be reached (for example the link between the VMs fails) the outbox accumulates and publishes later.
- **Duplicates:** each consumer records event_id in processed_messages inside its transaction and discards repeats.
- **Acknowledgements and retries:** manual ack after the transaction commits. On failure, 3 retries with growing delay (1 s, 5 s, 30 s, using TTL delay queues) and then the \<queue>.dlq queue.
- **Failed messages:** an alert fires if a dead-letter queue has messages; a script replays them after the cause is fixed.
- **Ordering:** no global ordering. Where it matters, the consumer resolves it: version for availability, and state machines that reject illegal transitions.

### 3.5 Permission matrix

| Resource | Visitor | User | Manager | Service |
| --- | --- | --- | --- | --- |
| Catalogue and availability | Read | Read | Read | — |
| Virtual queue | — | Own entry only | — | — |
| Hold and order | — | Own only (404 otherwise) | — | — |
| Ticket | — | View if holder or payer; cancel only if holder | — | — |
| Account and password | — | Own only | Own only | — |
| Friends and profile | — | Own only | Own only | — |
| Create events | — | — | Yes (becomes the owner) | — |
| Pause, resume, prices, cancel and sales totals of an event | — | — | Owner only (404 for another manager; 403 for a user) | — |
| Payments and refunds | — | — | — | Only with a service token |

To prevent resource enumeration, a resource belonging to someone else answers 404, not 403; 403 is reserved for operations forbidden by role.

## 4. Technical mechanisms and tools

Versions are proposed major lines; the repository pins them with the tag and digest of every image in the Compose files. Each row states whether the mechanism is **implemented, planned** or **not applicable.**

### 4.1 Proposed technology stack

| Layer | Tool | Version (proposed) | Rationale |
| --- | --- | --- | --- |
| Services | Python + FastAPI + Uvicorn | Python 3.12 | Fast API development with generated OpenAPI contracts |
| Data access and migrations | SQLAlchemy + Alembic | SQLAlchemy 2.x | Versioned migrations per service |
| Databases | PostgreSQL | 16 | Transactions, partial unique indexes and an atomic UPDATE over the chosen seats |
| Cache and queue | Redis | 7.x | Availability cache; sorted set for the queue |
| Broker | RabbitMQ | 3.13 | Durable queues, publisher confirms, TTL retries and dead-letter queues |
| Edge proxy | Traefik | v3.x | Only published port: TLS, per-IP rate limiting, balancing of the API gateway instances, static files of the web-client; no business logic |
| API gateway | Traefik, second instance group (2 instances) | v3.x | Per-account rate limiting keyed on the Authorization header, routing by path and X-Event-ID, active health checks, X-Request-ID; no business logic |
| Event gateway | Traefik in the event stack | v3.x | Balances the reservation instances; reachable only through the link network |
| Web interfaces | HTML and JavaScript without a framework, served by nginx | nginx 1.27 | Minimal user and manager clients; static files |
| Orchestration | Docker Engine and Docker Compose | 24+ / v2 | Enough for one host with two stacks; replicas with --scale; images for linux/amd64 and linux/arm64 |
| Observability | Prometheus, Grafana, Loki, Promtail | 2.x / 11.x / 3.x | Metrics and logs with dashboards; Prometheus scrapes the event stack over the link network and Promtail reads the container logs of both stacks |
| Load testing | Locust (Python) | 2.x | Scenarios written in Python; p95, error rate and throughput exported per run |
| CI | GitHub Actions | — | Lint, tests, images and contract verification |

### 4.2 Routing, discovery and replication

| Mechanism | Status | Essential configuration | Verification |
| --- | --- | --- | --- |
| Routing and load balancing | Implemented (Traefik in front, Traefik as API gateway) | Traefik balances the API gateway instances and serves the static files of the web-client; the API gateway has prefix rules (/v1/events to catalog, /v1/queues to queue, /v1/auth to auth, /v1/profile and /v1/friends to profile). Purchase paths (/v1/holds, /v1/orders, /v1/tickets/{id}) are matched by path and X-Event-ID and forwarded over the link network to the event gateway of the event stack, which balances the reservation instances in round robin. X-Served-By header with the container id | E2: with --scale catalog-service=4 and reservation-service=2 the per-instance distribution is read from the API gateway metrics |
| Discovery and instance add and remove | Implemented | Traefik Docker provider with labels on each stack; the API gateway resolves the services through the Compose internal DNS with active health checks. The route from the platform to the event stack is a static rule in the demonstration | Stop and start an instance and watch it leave and join the router without reconfiguration |
| Replication of stateless services | Implemented (catalog ×2, reservation ×2) | State lives in PostgreSQL, Redis and RabbitMQ, not in the process | The same request served by any instance gives the same result |
| Autoscaling and event stack deployment | Planned (real context only) | A deployment script deploys the event stack on its hosts before the sale and adds its route; a reactive margin and scale-down are described in 1.5. The demonstration scales by hand | — |
| Database replication | Not applicable | Documented limitation; each event database is a single instance | — |

### 4.3 Health and recovery

| Mechanism | Status | Essential configuration | Verification |
| --- | --- | --- | --- |
| Process liveness | Implemented | GET /health/live: 200 if the process serves; does not query dependencies | docker kill and time until restart |
| Readiness to serve | Implemented | GET /health/ready: 200 only with its database and migrations OK (reservation does not need the broker: its outbox accumulates); 503 otherwise | Stop pg-reservation and check that the instances leave the load balancer |
| Removal from traffic | Implemented | Compose healthcheck (interval 5 s, timeout 2 s, 3 retries, 20 s start period) plus an active health check on /health/ready in the gateways | E3: 0 requests routed to a non-ready instance |
| Automatic restart | Implemented | restart: unless-stopped | Target M9: ready in ≤ 30 s |
| Loss of the whole host | Not tolerated | Total outage. Stopping only the event stack stops purchases while browsing continues (M10). Daily pg_dump of every PostgreSQL container to an external volume; documented manual restore | Restore test in the final report |

### 4.4 Timeouts, retries, circuit breaker and saturation

| Hop | Timeout | Retries | Behaviour |
| --- | --- | --- | --- |
| Client → Traefik → API gateway → service | 5 s | None on the server | 504 if exceeded |
| catalog → redis-cache | 100 ms | None | On failure, reads from catalog_db with a bounded query |
| reservation → payment | 1.4 s per attempt | Up to 2 (200 ms and 400 ms) with the same Idempotency-Key | Result PAYMENT_UNCERTAIN |
| payment → psp-sim | 1.0 s | None | Payment FAILED with failure_code=psp_timeout, or PENDING depending on the case |
| SQL queries on the hot path | statement_timeout 2 s; lock_timeout 500 ms | None | 503 with Retry-After |

- **Circuit breaker (pybreaker or equivalent):** between reservation and payment. It opens after 5 failures in 10 s, stays open for 30 s and then probes with one call. While open, checkout answers 503 payment_unavailable instantly.
- **Saturation:** rate limiting per IP in Traefik and per account in the API gateway (stricter on POST /v1/holds), a cap on simultaneous requests per instance, bounded connection pools (20 per instance) and a 429 or 503 answer with Retry-After. The virtual queue is capped at 3 × the event capacity and limits admission to a rate and to a maximum number of admitted users, both configurable (demonstration: 50 admissions/s and a cap of 1,000 admitted users).

### 4.5 Authentication, authorisation, secrets and encryption

| Measure | Status | Detail |
| --- | --- | --- |
| User authentication | Implemented | Passwords with Argon2id; 15-minute JWT; 7-day refresh token with rotation. Email verification and password-reset links are assumed delivered and written to a log; a reset link is single-use |
| Token verification (bypassed) | Simplified | All accounts are simulated, so the demonstration does not verify the token signature: services read the user id, role and expiry from the JWT payload and the gateway limits per account by the Authorization header. Real context: RS256 signature checked with the JWKS at the gateway (ForwardAuth to a small verifier) and in each service |
| Authorisation | Implemented | Each service reads the user and role from the token (signature not verified in the demonstration) and checks the role and verifies resource ownership in the service layer; foreign resources return 404. Manager operations check that the manager owns the event (404 otherwise) |
| Service tokens | Implemented | JWT with aud and scope per service for /internal routes; payment-service rejects calls without payments:write |
| Admission pass | Implemented | Opaque value per (user, event) issued by queue-service; reservation checks it against its admissions table, fed by admission.granted and admission.ended. It ends on payment, the third failed attempt, leaving the queue or 10 min without a hold |
| Network between stacks | Implemented | The link network is attached only to the containers listed in TB5; each store is on a private data network with its service only (TB3, 2.4) |
| Secrets | Implemented | Docker secrets or environment variables from a .env kept out of version control; .env.example without real values; per-service database credentials; the JWT private key only in aute-service |
| Encryption in transit | Implemented at the edge, planned between services | TLS in Traefik (local certificate); mTLS between services remains an improvement |
| Encryption at rest | Planned | Volumes on encrypted disk (LUKS), outside the demonstration scope |
| Data protection | Implemented | Minimal personal data (email and name); no card data stored (only simulated tokens) |
| Anti-abuse | Partially implemented | One queue entry per user and event, rate limits (including friend requests per sender), a cap on the queue and a friends-only beneficiary list; a CAPTCHA is planned |

### 4.6 Logs, metrics and correlation

| Mechanism | Status | Essential configuration | Verification |
| --- | --- | --- | --- |
| Structured logs | Implemented | JSON with timestamp, service, level, request_id, event_id, hold_id and a user hash; collected with Promtail and Loki from both stacks | Follow an X-Request-ID from the entry point through every service in Grafana |
| Metrics | Implemented | Prometheus with latency histograms and error counters per route and service; business metrics: holds_active, seats_sold, queue_length, queue_full_total, admitted_users, outbox_lag, dlq_depth, breaker_state, availability_staleness_seconds, attempts_exhausted_total | "Sale opening" dashboard used in the demonstration |
| Correlation | Implemented | X-Request-ID propagated over HTTP and as correlation_id in events | The same id appears in reservation logs, payment logs and in the payment.completed event |
| Distributed tracing | Planned | OpenTelemetry as an extension; correlation by identifier covers the course need | — |

### 4.7 Planned update and rollback

catalog-service will be updated from v1.0.0 to v1.1.0 (adds the optional field city_name to GET /v1/events/{id}, backward compatible) with an additive migration. Procedure: build and tag the image, start replicas of the new version next to the old ones with the same routing label, wait for ready, remove the old ones and verify. Rollback: start the v1.0.0 replicas again and remove the new ones; the additive migration does not prevent going back. The number of failed requests during the switch is measured (target: 0 5xx errors caused by the switch). Updating reservation-service would be done the same way in the event stack; it is not the chosen case because a failed switch would interrupt purchases.

## 5. Architectural decisions (ADR)

Each decision links a constraint to a solution, a rejected alternative and an accepted cost. Status of all: **accepted** for the intermediate submission; they will be reviewed with the results of the final submission.

| ID | Decision | Constraint or scenario that motivates it | Alternative considered | Accepted cost or limitation |
| --- | --- | --- | --- | --- |
| ADR-01 | A single service (reservation-service) assigns seats; the invariant is enforced in PostgreSQL with one atomic UPDATE over the chosen seats (WHERE status = 'FREE', all or nothing) and unique indexes. Each event has its own reservation database during its sales peak | Hundreds of users request the last seats at once; only one can win even with several service instances; one hot event must not slow the others | A distributed lock in Redis (Redlock) in front of the database; a single shared reservation database for all events | Writes concentrate in the event database (a bottleneck measured in E2) and it scales vertically. Data of several events lives in different databases, so a tickets-by-user table and a consolidation step are needed (ADR-12) |
| ADR-02 | The user chooses specific seats on the seat map (1 to 6 contiguous in one row) and holds them all or none; there is no seat swap | The product requires people to choose where they sit and to sit together; a hold must be easy to explain and verify | Best-available allocation by zone with seat swaps (less contention, no choice) | More 409 answers on popular seats, mitigated by the queue and the cap of admitted users; changing seats means cancelling and holding again, which counts as an attempt (R10) |
| ADR-03 | Virtual queue (queue-service with Redis) capped at 3 × the event capacity, with rate-limited admission, a cap of admitted users and an admission pass per user and event | Opening with 100,000 users in the real context (5,000 in the demonstration): without a queue, thousands of holds per second hit the reservation database | Only rate limiting at the gateway | Adds waiting and one more component on the purchase path. Redis state is volatile (AOF): if lost, users re-enter the queue and nobody can start a purchase meanwhile (accepted limit of the first version) |
| ADR-04 | catalog-service serves queries from an availability copy in Redis fed by events, with a maximum age of 5 s, behind a front door that carries all browsing traffic | Queries exceed confirmations at least 40 to 1 at peak and must scale without touching the inventory | Reading from the reservation database or from a shared replica | A seat may show as free when it is already sold; POST /v1/holds rejects it with 409. Adds event synchronisation and a full resync |
| ADR-05 | One store per service, each in its own container (PostgreSQL or Redis) on a private data network; the reservation database of an event runs in its event stack | Clear data ownership with nothing to justify about shared storage; a failing store affects only its service; the hot spot is isolated so that it can be measured | One PostgreSQL server with a logical database per service; a single shared database | About 0.4 GB more memory and more containers to back up and operate |
| ADR-06 | Asynchronous events with a transactional outbox and idempotent consumers for availability, payments, admission and friendships | If the catalogue is down, reservation must not fail; if reservation crashes after charging, the event must not be lost; if the link between stacks fails, no event can be lost | Synchronous HTTP calls between services; distributed transactions (2PC) | Eventual consistency; the outbox relay and dead-letter queues must be operated |
| ADR-07 | Checkout with a synchronous call to payment, an authoritative event and reconciliation; PAYMENT_UNCERTAIN state; a declined payment ends the hold | A payment timeout leaves an uncertain result that the user must be able to resolve; 30 % of simulated payments are declined | Synchronous call only; an external saga orchestrator; keeping the hold after a decline | Extra states and a reconciler; the user may see "uncertain" for up to 120 s; a decline counts as a failed attempt |
| ADR-08 | Idempotency with Idempotency-Key, backed by unique indexes (one active reservation per buyer and event) | A lost response triggers a retry that must not hold or charge twice | Trusting the client not to retry; exactly-once delivery from the broker | A key table with 24 h retention and a small per-request cost |
| ADR-09 | Anti-scalping policy: 1 ticket per person and event, up to 6 beneficiaries (the buyer and friends with at least 24 h of friendship before the sale), named ticket with no transfer | Prevent scalpers from accumulating tickets or moving them after purchase | Real identity verification; transfers with a price cap | Does not stop fake accounts in the demonstration. A friend can block another's slot for 10 min with a hold; mitigated by requiring an accepted friendship |
| ADR-10 | Short-lived JWT read locally by each service (signature verification bypassed in the demonstration because accounts are simulated; RS256 with JWKS in the real context); reservation keeps a local copy of friendships and admissions fed by events | The purchase path must not depend on auth-service, profile-service or queue-service on every request | Introspection or a centralised session; a synchronous friendship check | Revocation takes up to 15 min; blocked accounts are handled with a short deny list; a removed friendship may still be accepted for a few seconds |
| ADR-11 | Everything in Docker: one Linux host with two Compose stacks (platform and event), Traefik at the edge, a separate API gateway and a third Traefik as the event gateway; no VMs and no Kubernetes | The brief allows local execution; the priority is reproducibility on any Linux host that meets the minimum requirements (1.5); purchases must be separable from browsing | Two VMs (platform and event); Kubernetes (K3s) with autoscaling | Losing the host is a total outage; services, observability and, if needed, the load generator share CPU and memory; no autoscaling |
| ADR-12 | Capacity is provisioned per event before the sale (an event stack with its own database on dedicated hosts), with a reactive margin; when the peak ends the event is settled into the common database (real context) | A host takes minutes to be provisioned, so reacting to the opening is too late; each event has a different size; the hot spot must not spread to other events | Purely reactive autoscaling; one shared reservation database for all events | The plan can be wrong (the reactive margin covers part of it); settling pauses the admissions of that event briefly; not reproduced in the demonstration |
| ADR-13 | Traefik is the edge proxy and a separate API gateway (a second Traefik, 2 instances) limits per account (by the Authorization header) and routes by path and event id | Identity-aware limits and per-event routing should not live in the component that terminates TLS and balances; the gateway can be replaced or scaled apart | One Traefik for everything; a dedicated gateway product such as Kong (not known to the team); gateway logic as a library inside each service | One more hop and component (extra memory on the host, to be measured in the smoke test); JWT verification at the gateway (ForwardAuth to a small verifier) is left for the real context |
| ADR-14 | Identity is split in two services: auth-service (credentials, registration, login, password recovery, token issuing) and profile-service (personal data and friends), linked by user.registered | About 100,000 logins hit the platform in the minutes before an opening, and Argon2id hashing is CPU-heavy; credentials are the most sensitive data; profile and friends change often and carry little load | One identity service (previous design); three services with registration apart from login (rejected: both need the same credentials) | One more service and store; the profile is created asynchronously, so it can appear a moment after registration; the brief does not reward more services, so the split rests only on load and sensitivity |

## 6. Planned validation

7 reproducible experiments will be run against the targets in section 1.6. Each will have a script in tests/ (Locust for load, shell and SQL scripts for verification), a dataset loaded with scripts/seed.sh and an environment record (VMs, image versions, duration). Results and their analysis arrive in the final submission; here the load, metrics and expected result are fixed. The test environment is the host of 2.4 (recommended requirements of 1.5), with the load generator on a second machine.

| ID | Experiment | Load and environment | Metrics | Expected result |
| --- | --- | --- | --- | --- |
| E1 | Last seats under concurrency, repeated requests and sell-out | Class B event (5,000 seats). (a) 200 virtual users hold the same block of 6 seats at once; (b) 200 users hold random blocks of 1 to 6 seats over 10 free seats; (c) each repeats 5 times with the same Idempotency-Key; (d) the winners pay (70 % approved); (e) on a class C event (1,000 seats) more demand than seats until sell-out. 10 repetitions | 201 and 409 codes, HELD and SOLD seats, tickets per seat and per person (SQL invariant query), admitted users against the cap | (a) exactly one 201; (b) no overlap and at most 10 seats sold; 0 seats with more than one holder; 1 reservation per user after retries; 0 duplicate charges; (e) 100 % of the capacity sold and no seat left HELD after the holds expire; admitted users never above the cap (M5, M6, M15, M17) |
| E2 | Traffic peak and scaling | Normal load (200 users, 50 req/s) versus peak in phases for 10 min with a 2-min ramp-up: about 1,000 availability req/s, then about 1,000 queue polls/s with 80 holds/s offered (50 admitted) and 25 payment attempts/s. Variants: catalog ×1, ×2, ×4 and reservation ×1, ×2; with and without the admission cap. Class B event; the queue-full case on a class C event | p50 and p95 latency per journey, throughput, errors, CPU per container, connection use and locks in reservation_db, queue length; login p95 in a separate run at 20 logins/s | Catalogue throughput improves as instances are added until the vCPUs of the host saturate; reservation database writes appear as the bottleneck for holds; with the admission cap the hold latency stays within M2; the queue and the "queue full" page meet M14 and M15; M16 (M1 to M4, M14 to M16, M20) |
| E3 | Failure during a reservation | (a) psp-sim slow, then docker stop payment-service during a checkout; (b) kill -9 of one reservation instance while holds are created; (c) stop the event stack (reservation) with availability queries active; (d) stop queue-service | Responses, seat and order states, time to recovery, refunds | (a) PAYMENT_UNCERTAIN, the client resolves by polling, a late success is refunded; (b) a retry with the same key returns the same reservation; (c) queries ≥ 99 % successful and recovery in ≤ 30 s; (d) nobody can join the queue and browsing continues (accepted limit) (M9, M10, M12) |
| E4 | Unauthorised access | User B tries to view and cancel A's hold, order and ticket; an ordinary user calls POST /v1/manager/events, price changes, pause and cancel; a manager acts on another manager's event; /internal routes; expired or missing token; an ended admission pass; a beneficiary who is not a linked friend; a second ticket for the same event; an attempt to transfer a ticket | HTTP code, response body, audit logs | 100 % rejected (401, 403 or 404 as appropriate); no data leak; no transfer operation exists (M11) |
| E5 | Update and rollback | catalog-service v1.0.0 to v1.1.0 under a constant 100 req/s, and back to v1.0.0 | 5xx errors and latency during the switch, switch time | 0 5xx errors attributable to the switch; compatible contract; rollback without data loss (M13) |
| E6 | Hold expiry and attempts | A hold with its duration reduced to 30 s by configuration (declared in the report); no payment; then declined payments until the third failed attempt | Time until the seat is FREE, attempts counted, the pass and the user position in the queue, availability shown | Seats free in ≤ 15 s after expiry; after the third failed attempt the pass ends and the user returns to the back of the queue (M8) |
| E7 | Availability staleness | Seat purchases with an availability query every 500 ms | Difference between the state change and its reflection in GET /availability | p99 ≤ 5 s (M7) |

#### Feasibility and limits

- The load generator competes with the services for CPU if it shares the host; it will run on another machine whenever possible and the case where it does not will be recorded.
- Test users and their JWTs are generated in advance with the seed (and renewed when they expire) so the registration cost is not measured in the load. The data of the seed is described in the repository.
- The deployment of event stacks on their own hosts, the settling of an event and targets M18 and M19 describe the real context and are not verified in the demonstration; conclusions are limited to the load and resources tested and are not extrapolated to the 100,000 users of the real context.
- The values in section 1.6 are targets: after a smoke test they will be adjusted if needed, recording the difference.
