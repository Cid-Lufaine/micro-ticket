# Inventory for the final delivery

> Snapshot of 2026-12-28, before and after joining the two code bases. What is done and what is left: [`work-plan.md`](work-plan.md).

Sources compared:

- **Local TicketGuard** (branch `salas-con-forma`, commit `085722d`): queue, reservation, payment, psp-sim, auth, common library,
  contracts, deploy in two stacks, web-client, load tests.
- **Group repository** (`git.timewire.fr/torineos/Microservices_tickets`):
  - `main` (`86f7ae9`): auth, profile, payment, psp-sim at the root, `docker-compose.yml`, CI in Drone.
  - `feat/catalog-service` (`88407fc`, Tzyy Shyuan Yang): catalog-service.
  - `p4-services` (`12fdf9d`, mike): updated profile-service, its own web-client, 500-user seed.
  - `infra` (`8b33655`, torineos): development compose file with shared postgres/rabbitmq/redis.
  - `feat/queue` (`7b8429f`): old version of the local work. Replaced by `salas-con-forma`.
  - `torineos-patch-1`: only README changes.

Criterion: the course statement (`Project_01_Microservices_Reservations.pdf`) and the SAD (the same PDF in both repositories; the group's
`docs/SAD.md` is its markdown version), plus the rules of `CLAUDE.md`.

## 1. Repeated services: which one stays

| Service | Local version | Group version | Kept |
|---|---|---|---|
| payment-service | `Idempotency-Key` header = `order_id`; signed service token with `aud` and `scope`; uncertain result with reconciliation; outbox and consumer with retries at 1 s/5 s/30 s and DLQ; tests against PostgreSQL | Idempotency key in the body; "query, then insert" (two simultaneous charges with the same key call the PSP twice and the second fails with 500); a PSP timeout returns 503 without recording the payment; refund and `processed_messages` in separate transactions; no stepped retries | **Local** |
| psp-sim | Idempotent by `reference`; injectable failures (`normal`/`slow`/`down`); the charge goes on even if the client hangs up (allows testing the uncertainty) | Random approval with a delay, no idempotency and no injectable failures | **Local** |
| auth-service | RS256 with published JWKS; opaque refresh token with rotation; attempt limits; publishes `user.registered` through the outbox; metrics | HS256 with a shared secret; empty JWKS; same `/v1/auth/*` routes; its own outbox | **Local** |

## 2. Services only the group had: incorporated

| Service | Origin | State | What connecting it needed |
|---|---|---|---|
| catalog-service | `feat/catalog-service` | Public routes `/v1/cities`, `/v1/events`, `/v1/events/{id}/availability`, `.../seatmap`; manager routes `/v1/manager/*`; consumes `availability.changed/snapshot` into Redis | See §3: its `event.published` and `event.status_changed` messages did **not** meet the contracts and reservation could not have created the seats |
| profile-service | `p4-services` (newer than `main`) | Profile, friends, requests; consumes `user.registered`; publishes `friendship.created/removed` through the outbox | Fits the contracts (§3). It lacked stepped retries in the consumer and its queues in `definitions.json` |

With the real catalog and profile, the stubs `scripts/catalog.py` and `scripts/profile_stub.py` stay only for isolated tests.

## 3. Contact points: how each side worked and what broke on joining them

| Connection | Producer → consumer | Compatible | Detail |
|---|---|---|---|
| `user.registered` | auth (local) → profile (group) | Yes | profile reads `data.user_id` and `data.email`; local auth sends them |
| `friendship.created/removed` | profile (group) → reservation (local) | Yes | Same fields (`user_id`, `friend_id`, `since`). The group's envelope used `schema_version: "1"` as text, no `correlation_id` and `+00:00` instead of `Z`; the local `Envelope` accepts it, but it breaks the JSON Schema |
| `event.published` | catalog (group) → queue and reservation (local) | **No** | `owner_id` missing; zones sent as `{zone_id, rows_count, seats_per_row}` while the contract asks for `{zone_id, price, rows}`; no `venue_class` and no shaped venues |
| `event.status_changed` | catalog → queue and reservation | **No** | Sent `old_status/new_status`; the contract asks for `status` and `sale_opens_at` |
| `availability.changed/snapshot` | reservation (local) → catalog (group) | Yes | catalog uses `zone_id`, `available`, `held`, `sold`, `version`; drops old versions |
| User JWT | auth (local) → catalog (group) | With configuration | catalog verified HS256 by default and its `jwks_url` pointed to profile-service |
| User JWT | auth (local) → profile (group) | Yes | profile did not verify the signature (since M11 every service does) and reads `sub` and `role` |
| Publishing of catalog | catalog → RabbitMQ | Weak | Published directly, without an outbox, and **swallowed the exception** if RabbitMQ was down: the event was lost and the concert never reached queue/reservation |
| Consumer of catalog | RabbitMQ → catalog | Weak | Without `processed_messages` or DLQ (the monotonic version avoids the damage) and, if RabbitMQ was not there on start, the loop ended silently and never consumed again |
| Seat map | catalog `/v1/events/{id}/zones/{z}/seatmap` and reservation | Reviewed | The seats belong to reservation; catalog keeps a disposable copy (M12) |

## 4. Infrastructure, client and CI

| Piece | Local | Group | Decision |
|---|---|---|---|
| Deployment | `deploy/platform` + `deploy/event`, one database per service, private networks, Traefik, observability | `main`: a flat `docker-compose.yml`. `infra`: a shared postgres with port 5432 published, `latest` images, Traefik with an insecure API | **Local**. `infra` contradicts the SAD (shared database, exposed ports) |
| Web client | nginx, real accounts, queue, seat map, checkout, my tickets | `p4-services`: Python server with `demo-checkout` facades that **skip reservation** and call payment with the service token; profile and friends screens; operator console | **Local** as the base, with the profile, friends and operator screens against the gateway's real routes |
| CI | None | Drone (`.drone.yml`) only for the group's auth/profile/payment/psp-sim | GitHub Actions with tests per service and image builds |
| Seed | `scripts/seed.py`, `seeder.py`, shaped venues | `p4-services/scripts/seed.py`: 500 users with profiles and friendships | Unified: the group's users and the local events |

## 5. How `micro-ticket` was put together

1. Base: the tree of `salas-con-forma`, keeping its history.
2. catalog-service and profile-service brought to `services/`, **keeping the authorship** of each member (the statement asks each one to
   explain their contribution).
3. catalog adjusted to the contract of `event.published`/`event.status_changed` and moved to an outbox.
4. catalog and profile added to `deploy/platform`, to the gateway and to `definitions.json`.
5. Web client: profile, friends and operator screens.
6. CI in GitHub Actions.
7. Check: each service with `/health/ready`, the milestones of `scripts/` and a complete journey registration → profile → event published
   by catalog → queue → hold → payment → ticket.
