#!/usr/bin/env bash
# The whole round of measurements using the whole machine (VARIANT=max), without going back to the normal configuration
# between runs. About 70 min per repetition. Usage: round.sh [repetitions] [first]
set -uo pipefail
cd "$(dirname "$0")/../.." || exit
export VARIANT=max KEEP_STACK=1 LOAD_CPUS="${LOAD_CPUS:-6}"
one() { echo "== $(date +%H:%M:%S) $*"; bash tests/load/run.sh "$@" || echo "FAILED: $*"; }
for rep in $(seq "${2:-1}" $((${2:-1} + ${1:-3} - 1))); do
  export FROM=120 TO=180 DURATION=190
  for u in 20 75 150 300 600; do USERS=$u one e2 "max-u$u" 4; done
  USERS=75 one e2 max-r1-u75 1
  FROM=135 TO=250 DURATION=260 one e2 max-full 4
  unset FROM TO DURATION
  for c in 1 2 4; do one e7 $c; done
  RATE=50 one e7 2 # normal load
  FROM_REP=$rep one e1 "$rep"
  one e2full
  for s in e3b e3c e3d e6 e20; do one $s; done
done
unset VARIANT KEEP_STACK
echo "== $(date +%H:%M:%S) back to the normal configuration"
docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml up -d --wait --wait-timeout 180
docker compose --progress quiet --env-file .env -f deploy/event/compose.yaml up -d --wait --wait-timeout 180
