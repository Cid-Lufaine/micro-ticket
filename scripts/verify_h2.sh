#!/usr/bin/env bash
# Milestone H2. Shortens the hold and inactivity times by configuration and restores them at the end.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
deploy() {
  compose platform up -d --wait --wait-timeout 120 queue-service
  compose event up -d --wait --wait-timeout 120 reservation-service
}
hold=30 inactivity=20 grace=5
restore() { echo "Restoring the configuration of .env"; deploy; }
trap restore EXIT

HOLD_DURATION_SEC=$hold INACTIVITY_LIMIT_SEC=$inactivity INACTIVITY_GRACE_SEC=$grace deploy
bash scripts/run.sh verify-h2 --hold $hold --inactivity $inactivity --grace $grace

rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: no violation"
