# Instructions of stages 1 and 2 (translation of the prompt of 2026-12-03)

> Historical: both stages are finished. Kept because the author asked to be able to consult it at each change of stage.

Context: the repository is local only (do not configure remotes or try to push). Work in two stages, in order. If load runs are in
progress, wait for them to finish before changing anything.

STAGE 1 — Close Phase 5
1. Target of M2 in the demo: p95 of POST /v1/holds ≤ 600 ms with up to 50 admitted holds/s, including the 409 (the 800 ms belong to the real context). Check that the IMPs, the report and the analysis scripts use 600 ms.
2. Finish the pending runs with the final configuration (2 queue-service replicas, gateways at 512 MB): check of IMP-33, E2 with reservation ×1 and without cap, 10 repetitions of E1, and E3 b, E3 d and E6. At least 3 repetitions per level in the final measurements. With the machine plugged in; if it is on battery, stop and tell me.
3. Write docs/results.md: each target M with its result, whether it is met and why, the highest sustained level measured, the environment (16 logical CPUs, 8 physical cores, 31 GiB, generator on the same machine with a CPU quota) and the limitations. Present the burst of 200 at once as extra data of E1, not as M2. Do not adjust thresholds so that they pass.
4. Include in the report, as a proposal not applied, the optimisations of reservation: move consumers, outbox, sweeper and reconciler to a reservation-worker container; remove the pool's previous ping; reduce the statements of POST /v1/holds without touching the UPDATE ... WHERE status='FREE'; retry in api-gateway of the idempotent GETs of the queue.
5. Tick the boxes of Phase 5 in the plan, update docs/progress-phase-6.md, commit, merge fase-5-validacion into main and create the backup: git bundle create D:/respaldos/ticketguard.bundle --all (create the folder if it does not exist).

STAGE 2 — Phase 6: auth-service and demo ready to use
Branch fase-6-auth. Write the design first in docs/design-6-auth.md and go on without waiting for my approval, unless a decision contradicts the SAD; in that case stop and ask me.
1. auth-service according to the SAD (UC03 to UC05, 3.2, 4.5, ADR-14): register, login, refresh with rotation, password-reset and its confirmation, password change and /.well-known/jwks.json. Argon2id; 15 min access token and 7-day refresh token; its own auth_db on its private network; publishes user.registered through the outbox; the email is taken as verified and the mails (reset, verification) are written to a log; request limit in login and password-reset (429). Record the new decisions in docs/decisions.md.
2. queue-service and reservation-service keep reading the JWT as now (without verifying the signature, SAD 4.5). The token generator stays only for the load tests.
3. Web client: registration, login and password recovery screens; automatic renewal of the access token with the refresh token without interrupting the user; user name and logout in the header. If the refresh token expires, go back to the login screen.
4. Automatic seeder: on start, if the databases are empty, create through auth-service test accounts with readable names and known passwords, at least one with the manager role, their friendships (over 24 h old), and several events in different cities and venue classes with sale dates relative to the start: one already on sale, one opening after 3 minutes (to see the queue) and one later. Add a command to reset the data.
5. start.cmd at the root, for a double click on Windows: starts Docker Desktop if it is closed and waits until it is ready, starts both stacks, runs the seeder if needed and opens https://localhost. Add stop.cmd too.
6. README: how to start and stop, how to reset the data, the list of test accounts with their passwords, the URLs (shop and Grafana) and which files to edit to change the interface (and whether reloading the browser is enough or a container must be rebuilt).
7. Verification: tests of auth-service; M20 (p95 of login ≤ 500 ms at 20 logins/s); complete flow in the browser from registration to purchase; an unverified user cannot enter the queue (R2); regression of H1 to H4 and query of invariants.
8. Update the plan and docs/progress-phase-6.md, commit, merge fase-6-auth into main and create the backup again with git bundle.

At the end of each stage, give me a short summary: what was done, results of the verification, decisions I should review and anything pending.

Also, generate a copy of this prompt so that you can consult it at every change of stage.
