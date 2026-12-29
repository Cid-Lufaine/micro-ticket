#!/usr/bin/env bash
# Milestone H6 (about 2 min): real browser against Traefik, from registration to purchase, with auth-service.
# Publishes a new event (seeder event). Screenshots in scripts/out/h6/<run>/.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
run=$(date +%Y%m%d-%H%M%S)
export E2E_OUT="h6/$run"
out="scripts/out/$E2E_OUT"
mkdir -p "$out"
trap 'bash scripts/run.sh psp --reset >/dev/null' EXIT

bash scripts/run.sh seeder event --opens-in 5
compose platform --profile tools build -q e2e
compose platform --profile tools run --rm -T --no-deps e2e /e2e/h6.py </dev/null &
pid=$!
# The mails are written to auth-service's log (SAD 1.2): the browser asks for the link and it is read here.
until [ -e "$out/mail.want" ]; do
  kill -0 $pid 2>/dev/null || { wait $pid; exit $?; }
  sleep 0.2
done
address=$(cat "$out/mail.want")
for _ in $(seq 50); do
  link=$(docker logs ticketguard-platform-auth-service-1 2>&1 | grep -F "recovery) to $address" \
    | tail -1 | grep -o 'https://[^" ]*reset.html?token=[A-Za-z0-9_-]*' || true)
  [ -z "$link" ] || break
  sleep 0.2
done
echo "$link" >"$out/mail.txt"
wait $pid

rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: no violation"
echo "H6 verified"
