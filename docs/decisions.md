# Decisions — Virtual queue and sale

They resolve six contradictions or gaps of SAD v1.5 without adding synchronous calls, shared stores or real-time
dependencies of the purchase path on queue-service.

Principles applied:
- **One owner per datum.** Each datum is written by a single service.
- **No synchronous calls in the purchase path.** Events and local copies (as in ADR-10).
- **Rules that do not depend on the order in which messages arrive.** The services agree through data that both
  know (identifiers, deadlines).

## D1. queue-service publishes `admission.granted` and `admission.ended`

queue-service owns the pass; reservation-service keeps a read-only copy (table `admissions`) fed by those events.
Corrects table 2.2 of the SAD.

## D2. Outbox on a Redis Stream in queue-service

The state change and the message are written in the same Lua script (atomic):

```
Lua:    HSET entry status=ADMITTED pass=...   +   XADD q:outbox {admission.granted ...}
Relay:  XREADGROUP → publishes with publisher confirm → XACK + XDEL
```

With AOF, if the last second is lost, state and message are lost together. Consumers drop duplicates by `event_id`,
and recording a pass is idempotent by `pass_id`.
Rejected: PostgreSQL in queue-service (against ADR-03) and publishing after writing (double write).

## D3. The cap counts active passes

`active holds ≤ active passes ≤ cap`, because each pass allows at most one active hold (I3). queue-service needs no
data from reservation. The place is freed when the pass ends (PAID, ATTEMPTS_EXHAUSTED, LEFT, INACTIVE,
EVENT_CANCELLED).
Cost: an inactive admitted user takes a place for up to 10 min (configurable).
Changes the wording of R8 and aligns it with 4.4.

## D4. End of the pass and inactivity timer

**a) Third attempt.** reservation owns the counter: table `attempts` with key `(event_id, user_id, pass_id)`. On
reaching 3 it rejects new holds with that pass in the same transaction and publishes `hold.closed` with `attempts=3`.
queue-service ends the pass (DONE) and publishes `admission.ended (ATTEMPTS_EXHAUSTED)`. A new pass starts at zero
without any reset message.

**b) First hold.** New event `hold.created` (reservation → queue). Common deadline `inactive_expires_at` (already
sent in `admission.granted`):
- reservation rejects later holds (`403 admission_expired`);
- queue-service expires the pass at `inactive_expires_at + margin` (30 s) only if it received no `hold.created`.

If the broker is down longer than the margin, reservation respects the existing hold; only the counter of places is off
by one until the hold ends (D6).

## D5. One active entry per user and event

R8: at most one WAITING or ADMITTED entry. From DONE, LEFT or EXPIRED, `POST /entries` creates a new entry (new
`entry_id` and `pass_id`) at the end of the queue.

## D6. `pass_id` in `hold.created` and `hold.closed`

Both messages carry the `pass_id` with which the hold was made. queue-service **applies them only if that `pass_id` is
the one of the entry's valid pass** (entry `ADMITTED` and same `pass_id`). Otherwise (entry waiting, ended, missing or
with a later pass): ack, record in `processed_messages` and nothing else; neither the entry nor the counter of passes
changes, and nothing is published.

Without this datum, a late `hold.closed` of the previous pass could end the new pass of someone who joined the queue
again (D5): e.g. the user leaves with an active hold, joins again, is admitted, and then the old hold expires. A late
`hold.created` would stop the inactivity timer of the new pass, which would keep its place without a limit. SAD 3.4
did not include `pass_id` in `hold.closed`.

Consequence in D4b: a `hold.created` that arrives after the pass expired does not revive it. The hold that reservation
already accepted goes on and does not count for the cap until it ends.

## Minor adjustments

- **Direct entry:** if nobody is waiting and there is rate and room, the join script admits at once with the worker's
  own token bucket; a pass is always issued.
- **Expiry sweep:** every ≤ 5 s (M8).

## Contract changes

| Change | Kind |
|---|---|
| queue-service publishes `admission.granted` and `admission.ended` | Correction SAD 2.2 |
| Event `hold.created` (reservation → queue) | Additive, SAD 3.4 |
| `pass_id` in `hold.created` and `hold.closed` (D6) | Additive, SAD 3.4 |
| `ended_reason` in `QueueEntry` (IMP-8) | Additive, SAD 3.2 |
| Error `403 admission_expired` in `POST /v1/holds` | Additive, SAD 3.2 |
| Error `403 attempts_exhausted` in `POST /v1/holds` (IMP-6) | Additive, SAD 3.2 |
| `attempts` indexed by `pass_id` | Internal to reservation |
| `GET /psp/charges/{reference}` (IMP-21) | Additive, SAD 3.2 |
| Timeout reservation → payment: 1.2 s (IMP-25) | Deviation, SAD 4.4 |
| `reason=platform_failure` in `402 payment_declined` (IMP-19) | Additive, SAD 3.2 |
| R8: cap on active passes; one active entry per user | Rule |
| New entry allowed from a final state | State machine, SAD 2.3 |
| `GET /v1/seat-map/{eventId}`: seats that are not free (IMP-46) | Additive, SAD 3.2 |
| `friends_admitted`, `holder_ticket` and `has_purchased` in `QueueEntry` (IMP-48) | Additive, SAD 3.2 |
| queue-service consumes `friendship.*` and `ticket.issued` (IMP-48) | Broker topology |
| `GET /v1/beneficiaries/{eventId}` (IMP-49) | Additive, SAD 3.2 |
| Event `event.sold_out` (reservation → queue); reason `SOLD_OUT` in `admission.ended` and `QueueEntry`; error `409 sold_out` when joining (IMP-53) | Additive, SAD 3.2 and 3.4; migration 0007 |
| `POST /psp/charges`: approved 80 %, declined 20 % (IMP-54) | Only the default of the simulator, SAD 3.2 and R11 |
| Integration (2026-12-28): catalog-service routes in the OpenAPI (`/v1/cities`, `/v1/venues`, `/v1/venues/{id}/plan`, `/v1/events/...`, `/v1/manager/events`) | Additive, SAD 3.2 |
| Integration: profile-service routes in the OpenAPI (`/v1/profile/me`, `/v1/friends/...`) | Additive, SAD 3.2 |
| Integration: error codes `invalid_cursor`, `venue_not_found`, `zone_not_found`, `seat_not_found`, `price_missing`, `venue_date_taken`, `event_published`, `profile_not_found`, `friend_limit_reached` | Additive, SAD 3.2 |
| Integration: queues `catalog-service.events` (`availability.*`) and `profile-service.events` (`user.registered`), with retries and DLQ | Broker topology |
| Integration: catalog-service is the real producer of `event.published` and `event.status_changed` (the message contracts do not change; the group version sent other fields and was adapted) | Producer change |
| Integration: profile-service accepts the same email rule as auth-service (it rejected reserved domains such as `.test`) | Validation |
| `genre` on catalog events (create, update, list filter `?genre=`), for the catalogue page; not added to `event.published` (2026-12-28) | Additive, SAD 3.2 |
| M1 (2026-12-28): catalog manager API follows SAD 3.2 actions: `PATCH …/prices`, `POST …/pause`, `…/resume`, `…/cancel` (202). The integration's `PATCH /v1/manager/events/{id}` keeps only descriptive fields (genre, sale opening, cancellation window) | Correction to SAD 3.2 |
| M1: `POST /v1/manager/events/{id}/publish` (DRAFT → ON_SALE). SAD 3.2 has DRAFT but no route to leave it | Additive, SAD gap |
| M1: CLOSED is set by catalog when the event starts, never requested (SAD 1.x: "a manager cannot close a sale"; the integration allowed it) | Correction |
| M1: message `event.prices_changed` (catalog → reservation): every zone's price after a change while PAUSED (R14). SAD 3.4 lets prices change but says no message carries them | Additive, SAD gap |
| M1: `ticket.cancelled` data = SAD 3.4 fields (`ticket_id`, `order_id`, `reason`, `refund_amount_minor`) plus `event_id`, `holder_id`, `payer_id`, `seat_id`, `currency`, `cancelled_at`; reasons `HOLDER_CANCELLED`, `EVENT_CANCELLED` | SAD 3.4, completed |
| M1: `POST /v1/tickets/{id}/cancel` (holder only; payer → 403 `not_ticket_holder`, anyone else → 404; 409 `cancellation_window_closed`); no Idempotency-Key, repeating it answers the cancelled ticket | SAD 3.2 |
| M1: `GET /v1/manager/events/{id}/sales` in reservation (free/held/sold and revenue per zone), routed by `X-Event-ID` | SAD 3.2 |
| M1: error codes `prices_locked` (replaces `event_published`), `pause_window_closed`, `cancellation_window_closed`, `not_ticket_holder`; `Ticket` gains `cancelled_at`, `cancellation_reason`, `refund` | Additive |
| M3: `event.published` gains optional `cancellation_window_hours` (default 48) so reservation applies R12 without reading catalog; catalog lets it change only while DRAFT. A cancelled ticket frees its seat and its holder's claim; the reservation stays CONFIRMED and the order PAID (the sale happened); the refund is the seat's price | Additive |
| M4: the sold tickets of a cancelled event are cancelled by the sweeper (batches, every ≤ 5 s), not in the message handler: a payment confirmed at the same moment is caught by the next pass | Internal to reservation |
| M5: reservation consumes `event.prices_changed`. `reservation_seats.price_minor` keeps the price each seat was held at: it is what is charged and refunded, whatever the current price. A message ahead of its `event.published` is retried | Broker topology, additive migration 0005 |
| M5: `GET /v1/events/{id}/plan` is cached 5 s instead of 300 s, because it carries prices | Correction |
| M6: `GET /v1/events` filters `venue_class`, `from` and `to` (dates on `event_date`, both included) | SAD UC01 |
| M6: in `/sales`, revenue is what was paid for the tickets still `ISSUED`; 422 `event_mismatch` if `X-Event-ID` differs | SAD 3.2, completed |
| M13: `event_date` must be the day of `starts_at` at the venue (UTC-6 in the three cities), otherwise 422: R13 is enforced on it | Correction, R13 |
| M13: `GET /v1/manager/events` is paginated (`limit`, `cursor`, `next_cursor`), 20 per page | Correction to SAD 3.2 |
| M12: reservation repeats `availability.snapshot` for open events with a zone not announced for 10 s, and catalog answers `stale: true` when `as_of` (of the oldest zone) is over 30 s old. Without the repetition a quiet event would look like a failure | SAD S4, completed; additive migration 0006 |
| M12: `availability.*` gain optional `unavailable` (seats held or sold); `GET /v1/events/{id}/zones/{z}/seatmap` returns it with `as_of` and `stale`, public and without calling reservation | Additive, SAD UC02 |
| M12: sent availability messages are deleted from the outbox after 1 h, and their ids from catalog's `processed_messages` after 1 day (the version already discards repeats) | Internal |
| M14: per-IP limit in the edge Traefik on `/v1`: 100/s, burst 200 (`EDGE_RATE_PER_SEC`, `EDGE_RATE_BURST`; 0 disables it, as the load tests do). On Docker Desktop every client of the host shares one address, so it acts as a total there. The 429 is a `problem+json`, except on `/v1/auth`, where auth-service's own 429 must pass unchanged and the edge's is plain text. Replaces the "no per-IP limit" of IMP-39 | SAD 2.2, 4.4 |
| M15: `deploy/backup.sh` (`pg_dump` of the five databases) and `deploy/restore.sh`. Redis and RabbitMQ are not backed up: on restore the queue is emptied and rebuilt by sending again `event.published`, `event.status_changed`, `friendship.*`, `ticket.issued` and `ticket.cancelled` from the outboxes, so rows of those types must never be purged. Tested on 2026-12-29 on an empty copy of the platform (72 s, then a purchase) and over a running one (50 s) | SAD 4.3, completed |
| M16: `reservation-worker`, same image with `ROLE=worker`, runs the consumer, the outbox relay and the background loops; the two `reservation-service` instances (`ROLE=api`) only answer HTTP. One replica: without it nobody new can hold (admissions wait) but the API stays up. The API pool has no previous ping | SAD 2.4, changed; measured in `results.md` §5.1 |
| M11 (Mario, 2026-12-29): every service verifies the RS256 signature, the issuer and the expiry of the user token with auth-service's public keys (`JWKS_URL`). They are cached in memory, read again every 5 min and when a token brings an unknown key, at most once every 5 s. This is a second synchronous call between services, but outside the request path: with auth-service down, sales go on with the keys already read; only a service that has just started without them answers 503. auth-service joins the `link` network. Load tests and stubs sign with the real key, read from auth-db by `scripts/signing-key.sh` with access to Docker: the services have no test mode | SAD 4.5 and 2.4, changed |
| M9 (Mario, 2026-12-29): an instance that is leaving answers 503 in `/health/ready` while `/tmp/draining` exists, so the gateway drops it before it stops. A service accepts a schema newer than its own and never downgrades it: migrations only add. `CATALOG_VERSION` / `RESERVATION_VERSION` choose the image; default: the current version | SAD 4.7, completed |
| M9: `CatalogEvent.city_name`, optional: the name of the city, stored with the event; the migration fills it in for the existing ones, and the city of the venue is used if it is empty | SAD 4.7; contract, additive |
| M10 (Mario, 2026-12-29): `GET /v1/events/{id}/availability` reads the copy in Redis first, asks the database only for events without one, and each catalog instance reuses its last answer for 0.5 s (`availability_memory_sec`). `as_of` and `stale` keep their meaning. Version 1.2.0 | SAD 3.2, refined; measured in `results.md` |
| M17 (Mario, 2026-12-29): `Venue.shape` also takes `grand_stadium`, the venue of 20,000 seats of SAD 1.1, one per city. With data already present the seeder adds only the demo events that are missing | SAD 1.1, completed; contract, additive |
| M18 (Mario, 2026-12-29): `GET /v1/events/{id}/plan?view=sections` (outline, price and seats on sale of each zone, without the seats), `off_sale` in the seat map of a zone, and `zone_id` in `GET /v1/seat-map/{id}`. Without the parameters the answers are the same as before | IMP-46 and IMP-47, completed; contract, additive |
| M19 (Mario, 2026-12-29): `shape` in `GET /v1/events` (type of venue). `venue_class` stays, but class A holds two types (`stadium` and `grand_stadium`), so the shop filters by `shape`. The shop always sends `from`: today in venue time (UTC-6) unless a later day is chosen | contract, additive |
| M20 (Mario, 2026-12-29): new rule R16, no ticket is sold once the event has started. `POST /v1/holds` answers `409 sale_not_open` from `starts_at` on, without waiting for `CLOSED`; `expires_at` of a hold is never later than `starts_at`; creating an event in the past answers `422 validation_error`, and publishing or resuming one that has started `409 invalid_transition`. No new codes or fields | Gap of the SAD (it said that CLOSED is automatic, not when) |
| M21 (Mario, 2026-12-29): the names people read. Numbered sections take a letter for the floor (`101` is "Section A01", `301` is "Section C01"; `name` in the catalogue) and rows are shown as letters (`R05` is row E; the web client does it). `zone_id`, `row_id` and `seat_id` do not change, so tickets already sold and events already published stay valid. The theater and the auditorium keep their words ("Stalls", "Mezzanine left") | Names only, no contract change |
| K10 (mike, 2026-12-29, PR #6): `POST /v1/friends/requests/{requestId}:reject` (only the recipient, 204; anyone else or an answered request, 404). The sender is not told and may ask again | Contract, additive |
| K10 (mike, 2026-12-29, PR #6): joining the queue answers `409 already_has_ticket` to whoever already paid for a purchase in the event. Same rule as reservation (one paid purchase per person and event, also after cancelling its tickets), told before waiting. Someone who only holds a ticket paid by a friend can still join | Contract, additive (the code existed) |
| K11 (mike, 2026-12-29, PR #7): role `artist` (token, `user.registered`, accounts of the seeder), with the permissions of `manager`. Artists and managers get `403 forbidden` in the queue, in the purchase routes of reservation and in `/v1/friends` (SAD R17) | Correction, enum widened |
| K12 (mike, 2026-12-29, PR #7): `POST /v1/friends/requests` answers `429 daily_request_limit_reached` after 5 requests in 24 h, and one per recipient in 24 h; repeating it gives the same 202. New fields `daily_sent` and `daily_limit` (SAD R18) | Additive |
| K16 (mike, 2027-01-01, PR #12): a new password needs 10 to 128 characters with an uppercase letter, a number and a special character (IMP-56). Before, 8 to 128 without more rules. Recorded after it was merged | Correction, stricter validation |
| K16 (mike, 2027-01-01, PR #12): whoever cancels every ticket of their purchase can queue and buy again in the event (IMP-57). Replaces "also after cancelling its tickets" of K10. queue-service now consumes `ticket.cancelled`, whose schema does not change. Recorded after it was merged | Rule I3, relaxed; broker topology; migration 0008 |
| M36 (2027-01-02): `Account` has `identity_verified_at`; `SeedAccount` has `identity_verified`; `PUT` and `DELETE /v1/auth/identity-verification`; message `user.identity_changed` (auth → reservation); reason `not_verified` in `GET /v1/beneficiaries` (IMP-59) | Additive; broker topology; migrations auth 0004 and reservation 0009 |

## Implementation decisions

Taken in Phase 0. They do not change business rules.

- **IMP-2. `seats_unavailable`.** The SAD also uses `insufficient_inventory` (S3, step 2) for the same case. The only
  code is `409 seats_unavailable` (SAD 3.2).
- **IMP-3. reservation's database on a private network.** The table of SAD 2.4 places it in `event`; TB3 asks for one
  network per service and its store. `reservation_data` is used: not even event-gateway reaches the database.
- **IMP-4. Signed service token.** HS256 with a shared secret (`SERVICE_TOKEN_SECRET`), `aud` and `scope`. The user
  token was read without verifying its signature until M11 (2026-12-29).
- **IMP-5. Docker socket proxy.** Traefik discovers containers through a read-only proxy, one per stack, instead of
  mounting `docker.sock`. Adds a 64 MB limit per stack.
- **IMP-6. Error codes not defined in the SAD.** `bad_request`, `missing_header`, `unauthorized`, `forbidden`,
  `account_not_verified`, `insufficient_scope`, `not_found`, `method_not_allowed`, `validation_error`, `http_error` and
  `internal_error`, besides `admission_expired` (D4b). A pass with 3 attempts answers `403 attempts_exhausted`, which
  wins over `invalid_admission_pass` even if `admission.ended` has already arrived. The full catalogue is `ErrorCode` in
  the OpenAPI; a test prevents using codes that are not in it.

The numbering corresponds to points 2 to 6 of the review of Phase 0 (point 1 is D6).

Taken in Phase 1 (full design in `docs/design-1-queue.md`):

- **IMP-7. What counts for `3 × capacity`.** The active entries: WAITING + ADMITTED.
- **IMP-8. `ended_reason` in `QueueEntry`.** Additive field with the reason of the final state, so that the client can
  say "event cancelled" (S6, step 2). With `CANCELLED`: WAITING→LEFT and ADMITTED→DONE. With `CLOSED`: WAITING→LEFT
  (`EVENT_CLOSED`) and the passes end by themselves.
- **IMP-9. Strict rate.** A token bucket alone allows `rate + burst` in one second, which breaks M15. A 1 s sliding
  window is added, common to the worker and to direct entry.
- **IMP-10. `hold.closed` also stops the inactivity timer.** It proves that there was a hold even if it arrives before
  its `hold.created`.
- **IMP-11. Start of the worker.** It expires no passes during the margin (30 s) after taking the lock, so that the
  overdue `hold.created` are consumed first.
- **IMP-12. Opening of the admission.** Both things are needed: `ON_SALE` received and `sale_opens_at` reached. While
  `PAUSED` joining is possible, but nobody is admitted; inactivity keeps running, because the deadline is shared with
  reservation (D4b).
- **IMP-13. Static files with nginx.** The SAD assigns static files to Traefik (section 2.2 and table 2.4), but Traefik v3
  is only a proxy and cannot serve them. `web-client` (nginx) serves them behind Traefik.

Taken in Phase 2 (full design in `docs/design-2-reservation.md`):

- **IMP-14. Unknown pass.** reservation cannot tell an invented pass from one whose `admission.granted` has not arrived:
  with a valid format it answers `admission_not_ready` (retry in 1 s) and with an invalid one, `invalid_admission_pass`.
  The client must limit the retries.
- **IMP-15. Which answers are repeated.** The idempotency key (per user) only stores the 200 and 201. An error undoes the
  transaction, key included: it had no effect and is evaluated again.
- **IMP-16. Availability.** The hold does not write `availability.changed` to the outbox: it notes the zone in
  `availability_changes` in its transaction, and a publisher (every 1 s) moves the noted zones to the outbox with the next
  version. It keeps atomicity and does not serialise the holds of a zone.
- **IMP-17. Invalid seats and beneficiaries.** 0 or more than 6 seats, repeated or missing ones answer
  `seats_not_contiguous` in step 5. Two seats for the same person: `invalid_beneficiary` with
  `reason=duplicate_beneficiary`.
- **IMP-18. CANCELLED.** The sweeper cancels the ACTIVE holds of the event (`EVENT_CANCELLED`, no attempt counted).

Taken in Phase 3 (full design in `docs/design-3-payment.md`):

- **IMP-19. A platform failure does not count.** S2 6b counts an attempt if the payment "does not exist"; R10 says that
  platform failures do not count. R10 wins: missing charge, `psp_timeout` and deadline passed close with
  `PLATFORM_FAILURE` and no attempt. If the answer is synchronous: `402 payment_declined` with `reason=platform_failure`.
- **IMP-20. Every success without a sale is refunded.** The SAD asks for it in EXPIRED_UNPAID; it also applies to
  PAYMENT_FAILED (a charge taken as missing that appears later).
- **IMP-21. `GET /psp/charges/{reference}`.** Additive. Without it, a charge without an answer could never be resolved.
- **IMP-22. Payment deadline.** On moving to PAYING, `expires_at` is now + 120 s, less a 2 s margin so that the closing
  falls within M12. It never exceeds the original date by more than 120 s.
- **IMP-23. Which checkout answers are repeated.** 200, 202 and the errors with an effect (402, 409 after the charge),
  besides IMP-15. If the original request left no answer, the current state of the order is returned. Another key on the
  same hold does not charge again: it returns the state of its order.
- **IMP-24. Event cancelled during the payment.** PAYING→CANCELLED and order EXPIRED_UNPAID; a later success is refunded.
- **IMP-25. Deviation from SAD 4.4: 1.2 s per attempt.** reservation → payment uses 1.2 s instead of 1.4 s. With payment
  not answering, the SAD adds up to 4.8 s (3 × 1.4 + 0.2 + 0.4) and the measured 202 took 4.9 s, almost at the client's
  5 s limit. Now the worst case is 4.2 s. It is still above the 1.0 s of payment → psp-sim, which manages to answer PENDING.

Taken in Phase 4 (screens in `docs/design-4-client.md`):

- **IMP-26. Limit per account.** By the `Authorization` header (SAD 4.5). Intended total: 10/s with a burst of 20 on the
  `/v1` routes and 1/s with a burst of 10 on `POST /v1/holds`. The counter belongs to each api-gateway instance and Traefik
  alternates between them, so each one is configured at half (5/s and 10; 1 every 2 s and 5). If the number of replicas
  changes it must be adjusted; with a single healthy instance the effective limit is half.
  Any `/v1` route may answer `429 too_many_requests`.
- **IMP-27. `problem`.** Traefik generates no bodies of its own: an nginx without logic per stack gives the problem+json of
  503 and 429. Only what a gateway produces is replaced (429, 502, 504 and no healthy backend); the services' own 503
  (`payment_unavailable`, `queue_full`...) pass untouched. Adds a 64 MB limit per stack.
- **IMP-28. Static seat map.** *Replaced by the integration (2026-12-28): the plan comes from catalog-service and the
  friends from profile-service.* The plan, the friends and the tokens came from `demo.json` (simulating catalog, profile
  and auth). Since Phase 6 auth-service issues the tokens (IMP-44). Since 2026-12-09 the state of each seat comes from
  `GET /v1/seat-map/{eventId}` (IMP-46); the last word is still the answer of the hold.
- **IMP-29. Observability.** Prometheus and Grafana (only on 127.0.0.1, anonymous read access).

Taken in Phase 5:

- **IMP-30. Loki and Promtail.** Promtail reads the logs of both stacks through its own read-only proxy (IMP-5), not
  through `docker.sock`. Labels: stack, service, container and level; `request_id` is searched in the text (cardinality).
  7 days. Check: `bash scripts/verify_logs.sh`. psp-sim simulates an external system and does not receive the
  `X-Request-ID`. Adds 64 MB (proxy) to the 640 MB planned in the SAD.
- **IMP-31. Access log.** api-gateway and event-gateway write it in JSON: time, method, path, router, status, duration and
  `X-Request-ID`; no `Authorization` and no IP. The edge Traefik does not. Deviation from SAD 4.6: Traefik does not create a
  missing identifier; the service creates it and the gateway records it from the answer (`downstream_`). The web client
  always sends it. Adds one line per poll: at 1,000 polls/s, promtail reads about 1,000 more lines/s.
- **IMP-32. Deviation from table 2.4 of the SAD: two queue-service instances** (256 MB each, instead of one). One process
  saturates a core at about 390 polls/s; two replicas, at about 700 (poll p95 92 and 133 ms in two runs; join p95 219 ms in
  the second, above the 200 ms of M14). The admission lock, the outbox and the consumer already allowed several instances.
  Replicas and not Uvicorn processes: Prometheus reads each one through DNS. api-gateway discovers them through the socket
  proxy, like event-gateway (IMP-5), and answers 503 if none is left.
- **IMP-33. Gateways at 512 MB** (traefik, api-gateway and event-gateway; the SAD plans 128 MB). Adjusted after a smoke test
  (SAD 1.5): with 128 MB the kernel kills Traefik at about 340 polls/s. Checked on 2026-12-03: at 698 polls/s Traefik
  reaches 316 MB without restarts. Under the full load (E2, 10,000 waiting) it is not enough: the kernel killed it twice
  because of memory and the api-gateways reached the limit. With 1 GB (runs `mem-full` and `r2-full`) it also filled up;
  without 5xx from the queue (`w4-full`) it reached 698 MB.
- **IMP-34. Target of M2 in the demo: 600 ms.** p95 of `POST /v1/holds` ≤ 600 ms with up to 50 admitted holds/s, 409
  included (the demo column of SAD 1.6; the 800 ms belong to the real context). Measured only in E2
  (`tests/load/analyze.py`); the burst of 200 at once of E1 is extra data. Results in `docs/results.md`.

Taken in Phase 6 (auth-service, design in `docs/design-6-auth.md`):

- **IMP-35. Signing key in auth_db.** RS256 with a 2048-bit RSA key that auth-service generates the first time (advisory
  lock so that two starts do not create two) and stores in `signing_keys`; the `kid` goes in the header and the public key
  in `/.well-known/jwks.json`. There is no key rotation: the JWKS publishes the only key; rotating it is outside the scope
  of the demo.
- **IMP-36. Claims and answer of the login.** `iss=ticketguard-auth`, `sub` = `user_id`, `role`, `verified`, `iat`, `exp`
  (15 min) and `jti`. Login, registration with session and refresh also return `user` (id, email, role, verified) so that
  the client does not decode the token. Since M11 the other services verify the signature.
- **IMP-37. Opaque refresh token with rotation.** 256 random bits; the database only has its SHA-256. Each use marks it used
  and issues another of the same family valid for 7 days (the session expires after 7 days without use). Reusing an old
  one revokes the whole family (probable theft). `POST /v1/auth/logout` (additive to the SAD) revokes the family and
  always answers 204.
- **IMP-38. Argon2id with OWASP's minimums.** m = 19 MiB, t = 2, p = 1; hash in a thread and at most 8 at once per instance
  (about 150 MB in the worst case, within 384 MB). An unknown email also computes a hash so that timing does not reveal
  which accounts exist. Hashes with old parameters are recomputed on login.
  With glibc's dynamic mmap threshold the 19 MiB buffers were retained and the process reached the 384 MB limit at 20
  logins/s (the kernel killed it); the image sets `MALLOC_MMAP_THRESHOLD_=1048576` and `MALLOC_ARENA_MAX=2`, and the peak
  goes down to about 200 MB.
- **IMP-39. Limits of auth in memory and per email.** Login: 5 failures in 15 min and 30 attempts per minute per email;
  recovery: 3 per hour. Answers 429 `too_many_requests` with `Retry-After`. With a single instance the counter in memory is
  enough; with several it would have to go to Redis. The per-IP limit was added in the edge by M14; api-gateway does not
  apply its `Authorization` limit to `/v1/auth`.
- **IMP-40. Internal registration for the seeder.** `POST /internal/v1/accounts` (HS256 service token, `aud=auth-service`,
  `scope=accounts:seed`) creates accounts with role `manager` or unverified; public registration always creates a verified
  `user` (SAD 1.2: the email is taken as verified). The route is not published in the gateway.
- **IMP-41. Changing or recovering the password closes every session.** Revokes every refresh token and the pending recovery
  links. The current access token stays valid for up to 15 min (there is no revocation list). The client that made the
  change logs in again without asking for anything.
- **IMP-42. Mails in the log.** Verification and recovery are written to auth-service's `ticketguard.mail` logger; the
  recovery link is valid for 30 min and a single use. The answer to `password-reset` is 202 whether or not the account
  exists.
- **IMP-43. `user.registered`.** Published through the outbox (SQL, like payment). Since the integration profile-service
  consumes it.
- **IMP-44. Client with a real session.** The session lives in `sessionStorage` (one per tab, to try several accounts at
  once); the access token is renewed 60 s before it expires, and an unexpected 401 causes one refresh and a single retry. If
  the refresh fails, it goes back to `login.html?next=...` (only paths of the same site).
- **IMP-45. Opening of the queue per event.** `event.published` accepts an optional field `queue_opens_at` (not after
  `sale_opens_at`). queue-service stores the difference as the event's lead time; without the field it uses
  `QUEUE_OPENS_BEFORE_SALE_MIN`. If the queue would open after the sale, the message goes to the DLQ. It is an optional
  field, so the contract stays at v1. To create test events: `bash scripts/new-event.sh <queue_sec> <sale_sec>`.

Taken after Phase 6 (shaped venues and map with taken seats, 2026-12-09):

- **IMP-46. Seat map with taken seats.** Choosing seats without knowing which are taken caused many
  `409 seats_unavailable`. reservation-service exposes `GET /v1/seat-map/{eventId}` (with `X-Event-ID`, like its other
  routes): the list of `seat_id` held or sold, and `as_of`. It is informative; the assignment is still the hold's
  `UPDATE ... WHERE status='FREE'`. Each instance keeps the answer per event for `SEAT_MAP_CACHE_SEC` (1 s) so that polling
  does not reach the database; the client asks for it on opening the map and every 5 s (gateway limit per account: 5/s), and
  if a chosen seat appears taken it drops the selection and says so.
  Since M18 the overview draws no seats: each zone is coloured by how full it is (`/availability`, one request for every zone, each
  15 s). The seats of a zone travel only when it is chosen, and the 5 s polling asks for that zone (`zone_id`). In the venue of 20,000
  seats, opening the map and one section went from 1,262 KB to 53 KB.
- **IMP-47. Shaped venues and initial occupation (demo only).** There are four kinds of venue: square theater (900 seats),
  fan-shaped auditorium (about 2 thousand), elliptical stadium (about 5 thousand) and grand stadium (exactly 20,000: three tiers of
  18 sections with 18 rows, six prices; class A, like the stadium). The `x, y` coordinates of each seat and
  the plan (`plan`: stage, field and point they face) belong to the catalogue; `event.published` does not carry them. In the
  six demo events part of the seats are already taken (M20: up to 90% next to the stage and in the cheapest zones, from 5% in
  the rest, so that the map shows its whole gradient; `demand` in `scripts/catalog.py`): they do not go on sale (they are not in `event.published`). The test
  events (`seeder event`, `new-event.sh`) are complete, because the e2e tests choose fixed seats.
- **IMP-50. Which events start with seats taken.** While there is no authorised final version, every event made by a script is a
  test one and starts with seats taken by demand (`scripts/occupancy.py`): those of the seeder and the concerts of
  `seed_events_tickets.py`. The exception is `seeder event` without `--occupied`, because the e2e tests choose fixed seats. An event that a
  manager creates in the web console starts empty: the console never sends `blocked_seats` (a test of catalog checks that
  without them every seat goes on sale). The real events of the final version will be created that way.
- **IMP-53. End of the queue when everything is sold (R19).** Version 1.5 only said that a sell-out means selling the whole capacity (M17),
  not what happens to whoever waits: they kept their turn and entered to a map without seats. Now reservation-service, the owner of
  the seats, announces `event.sold_out` when every seat is **paid**. queue-service then ends every entry with `SOLD_OUT`, 200 every 0.1 s, those
  waiting and those choosing seats, and answers `409 sold_out` to new ones. The web client takes them to `sold-out.html`, which goes back to
  the shop after 60 s (a browser does not let a page close a tab that it did not open).
  While a seat is held the queue goes on: if that payment fails, the seat is for the next person. If a holder cancels a ticket, the message is
  sent again with `sold_out: false` and the queue opens. It is a message of its own, and not `availability.*`, because those carry the list of taken
  seats of every zone each few seconds and queue-service is the most loaded service.
- **IMP-54. The payment simulator approves 80 % of the charges** (R11 said 70 %). Asked for by the owner to help the sell-out test (E1 e, M17)
  reach the last ticket and so check the end of the queue (R19) under load. With three attempts per pass, 97.3 % of the buyers ended up paying
  at 70 % and 99.2 % do at 80 %. The other causes seen in E1 e were an error in the simulated buyer, corrected, and the circuit breaker opening when
  a single payment-service is overloaded, which more instances avoid (`results.md`, "Selling every ticket"). Results of 1.2.0 and of the first
  whole-machine round were measured at 70 %. An existing `.env` needs `PSP_APPROVAL_RATE=0.8`.
- **IMP-58. Slow queue for the demo.** queue-service copies its limit of active passes to each event when it is published. `scripts/demo.sh`
  lowers that copy to 5 for its own event, writing it in redis-queue from outside the services. So the queue moves when somebody
  finishes, which is the same rule as always with a smaller number. It is a tool of the demo: no service reads or writes the data of another,
  and the limit of the other events does not change.
- **IMP-59. Simulated email and ID check.** Since PR #14 the web client asks for a confirmed email and an official ID (2 minutes) before the
  queue, the map and the payment. It is a dummy: nobody looks at the document, and what is typed never leaves the browser. R2 is another
  thing: `verified`, in the token, which queue and reservation do enforce.
  Only the result is kept, in `accounts.identity_verified_at`: the web client sends `PUT /v1/auth/identity-verification` when both steps are
  done and `DELETE` to show it again. It is not in the token, because it gives no permission. auth-service publishes `user.identity_changed`
  and reservation-service keeps a copy (`identity_checks`) to answer `not_verified` in `GET /v1/beneficiaries`. Without it, a friend could
  receive a ticket before doing the check that they need to buy one. The map offers only friends of 24 h or more who did it; whoever already
  has a ticket is shown, disabled.
  Limits: `POST /v1/holds` and the queue do not look at it, so the API accepts whoever skips the page. Enforcing it makes sense when a real
  service does the check; the tests and load scripts use accounts without it. Accounts created before migration 0004 count as not checked.
  The seeder creates every verified account with it done except Carla, and `scripts/demo.sh` undoes hers each time: doing it is part of the demo.
  Updating with data: restart RabbitMQ so that it reads the new binding (README, Troubleshooting).
- **IMP-57. Buying again after cancelling everything.** I3 counted a confirmed purchase for ever, so whoever cancelled their tickets could not
  buy in that event again, although the seats were back on sale and the money refunded. Now only a purchase with some ticket not cancelled
  counts. In reservation, `reservations.active_buyer` becomes false in the transaction that cancels the last ticket, and the partial unique index of
  I3 includes it; the reservation stays CONFIRMED and the order PAID. In queue-service, `ticket.issued` adds to a counter of tickets per buyer
  and `ticket.cancelled` subtracts; at zero the buyer can join again. If the friend's ticket is cancelled but not the buyer's, or the other way
  round, nothing changes. reservation decides; the queue only saves a useless wait, and both agree once the message arrives.
  Updating with data: restart RabbitMQ so that it reads the new binding (README, Troubleshooting), and see LIM-8.
- **IMP-56. Password rules.** Registration, change and recovery ask for 10 to 128 characters, an uppercase letter, a number and a special
  character. auth-service decides and the client shows each rule while typing. NIST 800-63B, followed until now, advises length without
  composition rules; the stricter rule was preferred. Existing passwords go on working: login does not check it. The demo accounts
  (`/internal/v1/accounts`) keep the old minimum of 8, because `TicketGuard2026` has no special character; the seeder creates all of them there.
- **IMP-55. Three payment-service instances** (256 MB each, instead of one). At 30 to 35 payments/s a single one exceeds the 1.2 s per attempt and the
  circuit breaker stops every payment for 30 s: it happened in 1 of 3 sell-outs with the normal configuration and in 3 of 3 with the whole machine, and
  in none with three instances and nothing killed. With one of the three killed in the middle of the sale it opened in 2 of 6, and everything was sold.
  No change in payment-service: charges are idempotent by key in payment_db, and the outbox and
  the resolver take their rows with `SKIP LOCKED`. They use at most 60 of the 100 connections of payment_db. reservation reaches them through the DNS of
  Docker. To go back: `VARIANT=pay1` in the load tests, or `replicas: 1` in `deploy/platform/compose.yaml`.
- **IMP-52. What a friend request reveals.** Nothing about the recipient: the 202 and `daily_sent` are the same if the request is
  unanswered, expired or rejected. So, after 24 h, asking again always counts: an unanswered request is renewed (same row, new dates)
  and a rejected one is created again.
- **IMP-51. Demo users through the services.** The seeder creates the accounts, profiles and requests with the APIs of auth and profile.
  Only the friendships are written by profile-service itself (`profile-demo-seed`), because through the API they would be dated now:
  `friends` are 30 days old and `recent_friends` 4 hours, so that R4 can be seen working. The recent ones become valid
  with time, for sales that open 24 h after them.
- **IMP-48. Notices about friends in the queue.** Whoever waits in the queue learns that a friend is already choosing seats
  (they can buy the ticket: the user stays in the queue) and that a friend bought them a ticket (they can leave or stay to
  buy for other friends). So as not to load reservation's database with the polling of the queue (the SAD leaves that
  polling to queue-service), queue-service consumes `friendship.created`, `friendship.removed` and `ticket.issued` (without
  changing their schemas) and stores in Redis the friends of each user with the date of the friendship, the ticket of each
  holder and who has already bought.
  `GET /v1/queues/{eventId}/entries/{entryId}` adds, only if they apply: `friends_admitted` (friends with a valid pass whose
  friendship counts, R4), `holder_ticket` and `has_purchased` (I3: they can no longer hold). A friendship message older than
  the last one applied to the pair is ignored. The ticket notice arrives when it is issued, that is, after the payment; while
  the friend's hold is active the queue does not know (the map does, IMP-49).
- **IMP-49. Beneficiaries in the map.** reservation-service exposes `GET /v1/beneficiaries/{eventId}`: the user and their
  friends with `available` and the reason if not (`has_seat`: they already have a seat held or sold, I2;
  `friendship_too_recent`, R4), plus `can_buy` (false after confirming their purchase, I3). The list of the map showed everyone
  (since IMP-59, only friends who can receive a ticket) and disables whoever already has one, without forcing the user to be included; this avoids
  `409 beneficiary_already_has_ticket`. Only admitted users ask for it (within the cap of passes), every 5 s.
  I3 stays: one purchase per account and event. Whoever received their ticket from a friend did not buy, so they can make
  their own purchase for others; whoever already bought can neither queue (K10) nor hold again, unless every ticket of that purchase is
  cancelled (IMP-57).

## Known limitations

- **LIM-1. Late `hold.created`.** If the broker is down longer than the margin of D4b (30 s), queue-service expires a pass
  whose hold was already accepted and gives the place to someone else. While that hold is active (10 min, or 12 with
  payment) there may be more active holds than the cap. There is no overselling: the cap protects the load, not the
  inventory. `late_hold_created_total` (queue-service) counts the cases. The same excess happens if someone leaves the queue
  with an active hold (D6); that case is not counted.
- **LIM-2. psp-sim in memory.** If it restarts it forgets the charges: a PENDING one is taken as not made (`psp_timeout`).
- **LIM-3. Breaker with little traffic.** With payment stopped, each checkout takes up to 4.2 s; in series there are never 5
  failures in 10 s and the breaker does not open. It follows from counting per checkout (SAD S2) and only shows without
  concurrency.
- **LIM-4. Detection of an outage.** After a sudden crash of reservation, until Docker or the health check detects it a
  request may take 1 s to receive the 503; if the process hangs without dying, it waits until the health check removes it
  (about 7 s; the client gives up at 5 s). Afterwards the answer is immediate.
- **LIM-5. Open events in the queue.** The admission worker goes through every event of `q:events` 10 times per second: 48
  test events left open cost 25% of a core. Events are closed on moving to CLOSED.
- **LIM-6. Capacity of redis-queue.** About 392 B per entry (24 h) and 120 B per processed message (7 days); with 192 MB and
  `noeviction`, once full, joining the queue answers 503. The load runs use their own Redis volume.
- **LIM-7. 404 after restarting the edge.** A keep-alive connection opened while Traefik starts, before it loads its routes,
  receives `404 page not found` until it is closed. Reproduced without load on 2026-12-03: 34 of 60 connections stayed in 404
  and a new connection worked. In the full E2 there were 42,127 polls with 404 (analysis window).
- **LIM-8. The count of tickets per buyer starts with PR #12.** queue-service counts only the `ticket.issued` that it processes from then on. For a
  purchase made before, cancelling one of its tickets already lets the buyer join the queue, although reservation still refuses the
  hold if another one is valid; if all were cancelled before, the queue goes on refusing them. No seat or payment is affected. In the demo, a data reset avoids it. `deploy/restore.sh` sends `ticket.issued` and
  `ticket.cancelled` again, so a restore also leaves the count right.
