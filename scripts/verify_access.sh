#!/usr/bin/env bash
# Experiment 4 (K7): Unauthorised-access checks against the live deployed stacks via api-gateway.
# Usage: bash scripts/verify_access.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1

compose=(docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml --profile tools)
"${compose[@]}" build -q tools >&2
exec "${compose[@]}" run --rm -T --no-deps tools python verify_access.py "$@"
