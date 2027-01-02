# Design — Web client (Phase 4)

Separate HTML pages in `web-client/public`, ES modules without a framework, served by nginx behind Traefik.
The state lives in `sessionStorage` (one tab, one user); on refresh it is recovered from the services.

| Screen | Calls | Exits |
|---|---|---|
| `/queue.html` position and next poll | `POST`, `GET` (every `poll_after`), `DELETE entries` | ADMITTED → seats; `queue_full` → `queue-full.html`; final state → reason and joining again |
| `/seats.html` 1–6 adjacent, person per seat, inactivity time; "Hold & Pay" | `POST /v1/holds`, `GET holds?status=active` | 200/201 → payment; pass ended → queue |
| `/checkout.html` countdown, simulated card, pay, cancel | `POST checkout`, `DELETE hold` | 200/202 → order; 402 → seats, or queue without attempts |
| `/order.html` uncertain order or result | `GET order` (every `retry_after`) | success only with PAID |
| `/tickets.html` in my name / paid by me; filter, order, search | `GET /v1/tickets?role=`, `POST tickets/{id}/cancel` | |

The catalogue, account, profile, friends and manager screens were added in Phase 6 and in the integration.

Rules:
- One `Idempotency-Key` per operation and body; it is kept until a final answer and the retries use it.
- 503, 429 and no answer (5 s): notice with the `Retry-After` countdown. Queries are repeated by themselves; a purchase is
  repeated only if the user presses "Retry".
- Lost answer (S3): before repeating, the active hold or its order is queried.
- Pass ended for reservation and still ADMITTED in queue-service: the waiting screen ignores that pass until it changes.

## Storefront redesign (PR #9, #10 and #12, 2027-01-01)

PR #9 and #10 changed only the client. PR #12 also changed two rules of the services (IMP-56 and IMP-57).

- **Shop.** Without filters it opens with a carousel of up to 5 upcoming concerts and a ranking of the 4 with the largest share of
  seats taken. The share comes from `GET /v1/events/{id}/availability`, one request for each of the first 18 events of the list.
  In the demo it includes the seats that start as taken (`blocked_seats`), so it does not mean sales. The images are one per genre
  (`img/genres/*.webp`).
- **Event page.** Prices are grouped by tier, with the sections and free seats of each one; the map stays visible while scrolling. The
  description is a text of the client (`home.js`) chosen by title or genre when the event has none.
- **Seat map.** One tile per section with its price and how full it is, grouped by floor (A, B, C) in the large venues. The chosen seats,
  the person of each one and the total are in a bar that stays visible. Only the buyer is assigned by itself; the friend of each
  extra seat is always chosen by hand. This screen has no button to leave the queue, on purpose: the turn ends by inactivity.
- **Simulated card.** *Pay now* is enabled when the form is complete: name, 16 digits, an expiry date not in the past and a CVV of 3 or 4
  digits. Any invented number is accepted. The check is only of the client: the fields are emptied when paying, and nothing typed is stored or sent. The result is decided by psp-sim (IMP-54).
- **Passwords.** Registration, change and recovery mark each rule as it is met (`watchPasswordRules` in `forms.js`).
- **My tickets.** Filter, order and search work on the tickets already loaded, not on the server. "Going with" shows the friends with a
  ticket for the same event among the purchases of the user.
- **Confirmations.** `confirmDialog` (`core.js`) replaces the `confirm()` of the browser. A test presses `#modal-confirm`.
- **"?" notes.** `infoTip` (`core.js`) explains the rule behind each screen and cites its use case or rule.
