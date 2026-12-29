#!/usr/bin/env bash
# Experiment E5 (SAD 4.7): updates a service from v1.0.1 to v1.1.0 with traffic and rolls it back, without cutting any
# request. About 5 min. Leaves the service at its current version.
# Usage: bash scripts/upgrade_rollback.sh [catalog-service|reservation-service]
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 TARGET=http://api-gateway:8080 # inside: the per-IP limit of the edge would stop the generator
from=1.0.1 to=1.1.0 service="${1:-catalog-service}" gen=ticketguard-loadgen
case "$service" in
  catalog-service) stack=platform variable=CATALOG_VERSION ;;
  reservation-service) stack=event variable=RESERVATION_VERSION ;;
  *) sed -n 2,4p "$0" >&2; exit 2 ;;
esac
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
tool() { compose platform --profile tools run --rm -T --no-deps "$@" </dev/null; }
phase() { echo "$(docker exec "$gen" date +%s.%N) $1" | tee -a "$out/phases.txt"; }

# The new instances start next to the old ones; the old ones stop receiving requests, finish theirs and are removed.
replace() { # version
  export "$variable=$1"
  local old new id
  mapfile -t old < <(compose "$stack" ps -q "$service")
  compose "$stack" run --rm -T --no-deps "${service%-service}-migrate" </dev/null >/dev/null 2>&1
  # One at a time: starting takes CPU from the old ones, and two at once made a request wait more than its 2 s limit.
  for ((n = 1; n <= ${#old[@]}; n++)); do
    compose "$stack" up -d --no-deps --no-recreate --scale "$service=$((${#old[@]} + n))" "$service"
    mapfile -t new < <(compose "$stack" ps -q "$service" | grep -vFf <(printf '%s\n' "${old[@]}"))
    for id in "${new[@]}"; do
      for _ in $(seq 60); do
        [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" != healthy ] || break
        sleep 1
      done
      [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" = healthy ] || { echo "The new version does not start" >&2; exit 1; }
    done
  done
  sleep 3 # the gateway adds them when Docker marks them healthy
  for id in "${old[@]}"; do docker exec "$id" touch /tmp/draining; done
  # Traefik drops the containers that Docker marks unhealthy (3 checks, about 15 s). Stopping them before does cut
  # requests: each time one disappears, Traefik rebuilds the list and sends traffic again to the ones still draining.
  for id in "${old[@]}"; do
    for _ in $(seq 40); do
      [ "$(docker inspect -f '{{.State.Health.Status}}' "$id")" != unhealthy ] || break
      sleep 1
    done
  done
  sleep 3
  for id in "${old[@]}"; do docker stop -t 15 "$id" >/dev/null && docker rm "$id" >/dev/null; done
  [ "$(docker inspect -f '{{.Config.Image}}' "${new[0]}")" = "ticketguard/$service:$1" ] || { echo "Wrong image" >&2; exit 1; }
}
finish() {
  docker rm -f "$gen" >/dev/null 2>&1 || true
  bash scripts/run.sh psp --reset >/dev/null || true
  unset "$variable"
  compose "$stack" up -d --wait --wait-timeout 120 >/dev/null || true
}

for v in "$from" "$to"; do # each image from its tag, not from the working folder
  git archive "v$v" | docker build -q -t "ticketguard/$service:$v" -f "services/$service/Dockerfile" - >/dev/null
done
compose platform --profile tools build -q load
source scripts/signing-key.sh
trap finish EXIT
export "$variable=$from"
compose "$stack" up -d --wait --wait-timeout 120
bash scripts/run.sh psp --approval-rate 1 >/dev/null
out="tests/load/results/$(date +%Y%m%d-%H%M%S)-e5-${service%-service}"
mkdir -p "$out"
event=$(tool load python prepare.py B | tail -1 | tr -d '\r')
sleep 10 # event received; health checks of the gateway
compose platform --profile tools run -d --no-deps --name "$gen" -e OUT="/load/${out#tests/load/}" -e TARGET load \
  locust --headless --only-summary --exit-code-on-error 0 --stop-timeout 30 -f e5.py -u 70 -r 70 -t 270s >/dev/null
sleep 15 # first purchases in progress
phase "v$from"
sleep 20
phase "updating to v$to"
replace "$to"
phase "v$to"
sleep 20
phase "rolling back to v$from"
replace "$from"
phase "v$from again"
sleep 20
phase end
docker stop -t 40 "$gen" >/dev/null
docker logs "$gen" >"$out/locust.log" 2>&1
tool load python prepare.py status "$event" CANCELLED
rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken: $rows" >&2; exit 1; }
tool load python e5_report.py "/load/${out#tests/load/}" | tee "$out/report.md"
echo "OK  no request lost and no invariant broken; results in $out"
