#!/usr/bin/env bash
# Hito H3 (unos 5 min: usa los 120 s reales). Necesita el seed y los dos stacks arriba.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
start_payment() { compose platform up -d --wait --wait-timeout 120 payment-service; }
trap start_payment EXIT

bash scripts/run.sh verify-h3 main
compose platform stop payment-service
bash scripts/run.sh verify-h3 down
start_payment
bash scripts/run.sh verify-h3 recover

rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FALLO: invariantes violadas:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: ninguna violación"
echo "H3 verificado"
