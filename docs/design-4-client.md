# Design — Web client (Phase 4)

Separate HTML pages in `web-client/public`, ES modules without a framework, served by nginx behind Traefik.
The state lives in `sessionStorage` (one tab, one user); on refresh it is recovered from the services.

| Screen | Calls | Exits |
|---|---|---|
| `/queue.html` position and next poll | `POST`, `GET` (every `poll_after`), `DELETE entries` | ADMITTED → seats; `queue_full` → `queue-full.html`; final state → reason and joining again |
| `/seats.html` 1–6 adjacent, person per seat, inactivity time | `POST /v1/holds`, `GET holds?status=active` | 200/201 → payment; pass ended → queue |
| `/checkout.html` countdown, pay, cancel | `POST checkout`, `DELETE hold` | 200/202 → order; 402 → seats, or queue without attempts |
| `/order.html` uncertain order or result | `GET order` (every `retry_after`) | success only with PAID |
| `/tickets.html` in my name / paid by me | `GET /v1/tickets?role=` | |

The catalogue, account, profile, friends and manager screens were added in Phase 6 and in the integration.

Rules:
- One `Idempotency-Key` per operation and body; it is kept until a final answer and the retries use it.
- 503, 429 and no answer (5 s): notice with the `Retry-After` countdown. Queries are repeated by themselves; a purchase is
  repeated only if the user presses "Retry".
- Lost answer (S3): before repeating, the active hold or its order is queried.
- Pass ended for reservation and still ADMITTED in queue-service: the waiting screen ignores that pass until it changes.
