#!/usr/bin/env bash
# Milestone H4 (about 2 min): real browser against Traefik. Stops and starts reservation-service.
# Publishes a new demo event. Screenshots in scripts/out/h4/<run>/.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
H4_RUN=$(date +%Y%m%d-%H%M%S)
export H4_RUN E2E_OUT="h4/$H4_RUN"
out="scripts/out/h4/$H4_RUN"
mkdir -p "$out"
restore() {
  compose event up -d --wait --wait-timeout 120 reservation-service
  bash scripts/run.sh psp --reset >/dev/null
}
trap restore EXIT

bash scripts/run.sh seeder event --opens-in 40
compose platform --profile tools build -q e2e
compose platform --profile tools run --rm -T --no-deps e2e </dev/null &
pid=$!
for step in stop start; do
  until [ -e "$out/$step.want" ]; do
    kill -0 $pid 2>/dev/null || { wait $pid || true; echo "FAILED: the browser ended before \"$step\"" >&2; exit 1; }
    sleep 0.2
  done
  if [ $step = stop ]; then compose event stop reservation-service
  else compose event up -d --wait --wait-timeout 120 reservation-service; fi
  sleep 3 # let the gateway see the change
  touch "$out/$step.done"
done
wait $pid

rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: no violation"
echo "H4 verified"
