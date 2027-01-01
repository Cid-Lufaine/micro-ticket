# Presentation and demo script

Slides: [`slides.html`](slides.html) (open it in a browser; arrow keys to move, `F11` for full screen, print to PDF for a copy).
About 20 minutes: 10 of slides, 8 of live demo, 2 to close. The brief asks that **every member explains their part and how it talks to
the others**; the split below follows the folders of `work-plan.md` §4 and has to be confirmed by the group.

## 1. Who presents what (proposal)

| Part | Slides | Speaker | Has to be able to answer |
|---|---|---|---|
| Problem, services, decisions | 1–5 | Mario | Why a queue, why seats are taken with one `UPDATE`, what each decision costs |
| Accounts, friends, payments, access | 6, 9 | mike | What happens with a payment without an answer; what a stolen or forged token can do |
| Catalogue and availability | 7 | Whoever presents catalog-service | Why availability can be a few seconds old, and what is shown when it is older than 30 s |
| Peak, failure, update | 7, 8, 10 | Mario | Where the limit of each service is and how it was measured |
| Limits and close | 11 | Any | What is not implemented (SAD §7) |

## 2. Before starting (20 minutes earlier)

1. Plug the computer in. `start.cmd` (Linux: `bash deploy/up.sh`), then `bash scripts/verify_h0.sh`.
2. Approve every payment: `bash scripts/run.sh psp --approval-rate 1`.
3. Create the event of the demo: `bash scripts/new-event.sh 0 600` (queue open now, sale in 10 minutes). Open
   `https://localhost/#/event/<event_id>` with the id it prints: the shop is sorted by date, so with many events it is not at the top.
4. Open these tabs: shop as `ana@ticketguard.test`, shop as `bruno@ticketguard.test`, shop as `manager@ticketguard.test` (password
   `TicketGuard2026`), and Grafana → *Sale opening*. One tab for each account: the session belongs to the tab.
5. In Git Bash, in the project folder, leave ready the commands of §3.

## 3. Demo

| # | What to do | What to say | What is seen |
|---|---|---|---|
| 1 | Without logging in, show the home page and open an event | Browsing needs no account and does not depend on reservation | Featured concerts and ranking by demand; then prices, plan and free seats |
| 2 | Ana and Bruno join the queue before the sale opens; reload Ana's page | One place per person; reloading does not lose it | Positions 1 and 2, the same after reloading |
| 3 | The sale opens. Ana chooses 2 seats, picks Bruno for the second one in the bar below, and presses *Hold & Pay* | Tickets are named; only friends of more than 24 h can be chosen | Hold with a 10-minute countdown |
| 4 | Bruno opens the section Ana bought in | One `UPDATE` decides; whoever loses keeps nothing half done | Ana's seats are taken; the map colours each section by how full it is |
| 5 | `bash scripts/run.sh psp --delay-ms 8000`, and Ana fills in the card (`4532 1234 5678 9012`, a future date, CVV `123`) and presses *Pay now* | The provider does not answer in time: nobody knows yet whether it charged | "We are confirming your payment", never a success |
| 6 | Wait about 10 s | The reconciler asks with the same key: a single charge | The order becomes paid; tickets in *My tickets* for Ana and Bruno |
| 7 | `bash scripts/run.sh psp --reset`, then `docker compose --env-file .env -f deploy/event/compose.yaml stop reservation-service` | Failure of the whole purchase path | Buying answers "not available" with a retry; the catalogue goes on |
| 8 | `docker compose --env-file .env -f deploy/event/compose.yaml start reservation-service` | Nothing was lost: the state is in the database | Ana's tickets are still there |
| 9 | As the manager: totals of the event, pause, change a price, resume | Only the owner; another manager gets 404 | Seats free, held and sold per zone |
| 10 | `bash scripts/verify_access.sh` | 41 attempts to use what belongs to somebody else, with forged tokens too | `ALL 41 UNAUTHORISED-ACCESS CHECKS PASSED` |

In step 7 the event of the demo has to be the one of §2, and Bruno must still be in the queue or choosing.

**If something fails:** `bash scripts/verify_h6.sh` buys in a real browser on its own in less than a minute and leaves screenshots in
`scripts/out/h6/`. Without Docker, the slides hold every measured result.

## 4. Likely questions

- **Is the card real? Where is it stored?** It is only drawn: nothing typed there is sent or stored. The result is decided by the payment
  simulator, which approves 80 %.
- **Why not a lock in Redis for the seats?** The database already decides with one conditional `UPDATE`; a second source of truth could
  disagree with it (ADR-01).
- **What if queue-service loses its data?** People join again; no seat or payment is lost (ADR-03).
- **Why does reservation call payment synchronously?** The buyer is waiting for an answer. When there is none, the order stays uncertain and
  is settled by the message or by the reconciler (ADR-07).
- **What if auth-service is down?** Nobody new logs in, but services verify tokens with the keys they already read.
- **What if a message arrives twice or late?** Each consumer records the ones it has processed, and versions or states decide which one wins.
- **Is it exactly once?** No: at least once, with effects that can be repeated without harm.
