# Progress — Phase 6

> Historical note of 2026-12-07. The current state is in [`work-plan.md`](work-plan.md).

Phase 6 finished on 2026-12-07 on the branch `fase-6-auth`. **H6 met** (`bash scripts/verify_h6.sh`). Design in
`docs/design-6-auth.md`; new decisions IMP-35 to IMP-44 in `docs/decisions.md`.

- **auth-service** (UC03–UC05): registration, login, refresh with rotation and reuse detection, logout, password recovery and
  change, JWKS. RS256, Argon2id (m = 19 MiB, t = 2), access 15 min, refresh 7 days, its own `auth_db` on an internal network,
  `user.registered` through the outbox, mails to the log, 429 in login and recovery.
- **Web client:** events, login, registration, recovery, "My account"; token renewal without interruption; name and logout in
  the header; back to login if the refresh token expires.
- **Demo ready to use:** automatic seeder (14 accounts with password `TicketGuard2026`, a manager, an unverified account,
  30-day friendships, 3 events opening now, after 3 min and after 2 h), `deploy/reset-data.sh`, `start.cmd`, `stop.cmd`,
  `reset-data.cmd`, new README.

## Checks

| Check | Result |
|---|---|
| Tests: common, auth, queue, reservation, payment, scripts | 92, 17, 41, 97, 10, 6; no failures |
| M20: p95 of login at 20/s (3 runs, plugged in) | 134, 131 and 143 ms (goal ≤ 500); 0 errors, 0 restarts |
| H6: registration → purchase in the browser, renewal, R2, recovery | verified |
| Regression H0, H1, H2, H3, H4 and invariants | verified; no violations |
| `start.cmd` and `deploy/reset-data.sh` | start and seed from zero in ~1 min (images already built) |

M20 found that glibc retained Argon2id's memory and auth-service reached the 384 MB limit (4 restarts, 10 % of 503 in the first
run); it was fixed in the image (IMP-38) and the peak went down to ~225 MB. H0 had been failing since Phase 5 because of the
logs proxy without a health check; `verify_h0.sh` now accepts the proxies and the seeder.

## Pending then

- `start.cmd` was tried with Docker Desktop closed (it opens it and waits); not on a machine without built images.
- Rotation of the signing key and auth limits shared between instances are out of scope (IMP-35, IMP-39).
