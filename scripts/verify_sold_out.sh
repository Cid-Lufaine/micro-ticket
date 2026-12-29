#!/usr/bin/env bash
# The last ticket is sold: the queue empties and everyone sees the end of the sale (IMP-53). About 2 min.
# Creates its own event and cancels it at the end. Every charge is approved while it runs.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
trap 'bash scripts/run.sh psp --reset >/dev/null' EXIT

bash scripts/run.sh psp --approval-rate 1 >/dev/null
compose platform --profile tools build -q e2e
E2E_OUT=soldout compose platform --profile tools run --rm -T --no-deps e2e /e2e/soldout.py </dev/null
compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' \
  <tests/invariants/holds.sql | { ! grep .; } && echo "OK  tests/invariants/holds.sql: no violation"
