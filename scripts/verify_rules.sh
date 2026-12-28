#!/usr/bin/env bash
# Manager and cancellation rules on the running stacks (under 1 min): R12, R14, R15, UC01 and UC20.
# Creates its own event and cancels it at the end. Every charge is approved while it runs.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
trap 'bash scripts/run.sh psp --reset >/dev/null' EXIT

bash scripts/run.sh psp --approval-rate 1 >/dev/null
compose platform --profile tools build -q e2e
compose platform --profile tools run --rm -T --no-deps e2e /e2e/rules.py </dev/null
rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: no violation"
