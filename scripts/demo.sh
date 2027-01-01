#!/usr/bin/env bash
# Live demo of the queue at human speed (about 10 min). Creates "Evento Demo" in the largest venue, puts Ana at the
# front, Bruno in the middle and Carla near the end, and keeps the queue moving slowly while a person uses the three.
# Usage: bash scripts/demo.sh [--opens-in 180] [--people 60] [--pace 7] [--inside 5]
#   --opens-in  seconds until the sale opens: the time to log in with the three accounts
#   --people    people in the queue, the three included (20 or more)
#   --pace      seconds between one purchase and the next: the speed of the queue
#   --inside    people choosing seats at once. Only for this event: the normal limit does not change
# Every payment is approved while it runs. Ctrl+C ends it: the event stays on sale.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
opens=180 people=60 pace=7 inside=5
while [ $# -gt 0 ]; do
  [[ "${2:-}" =~ ^[1-9][0-9]*$ ]] || { sed -n 4,8p "$0" >&2; exit 2; }
  case "$1" in
    --opens-in) opens=$2 ;;
    --people) people=$2 ;;
    --pace) pace=$2 ;;
    --inside) inside=$2 ;;
    *) sed -n 4,8p "$0" >&2; exit 2 ;;
  esac
  shift 2
done
[ "$people" -ge 20 ] && [ "$inside" -ge 2 ] || { echo "At least 20 --people and 2 --inside" >&2; exit 2; }
compose() { docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml "$@"; }

echo "Creating the event..."
event=$(bash scripts/run.sh demo create --opens-in "$opens" | tail -1 | tr -d '\r')
[[ "$event" =~ ^[0-9a-f-]{36}$ ]] || { echo "The event was not created: $event" >&2; exit 1; }
# queue-service copies its limit of people choosing at once to each event when it is published. It is lowered here for
# this one (IMP-58), so that the next person only goes in when somebody finishes.
redis() { compose exec -T redis-queue redis-cli "$@" </dev/null | tr -d '\r'; }
for _ in $(seq 60); do
  [ "$(redis HEXISTS "q:$event:meta" cap)" = 1 ] && break
  sleep 0.5
done
[ "$(redis HEXISTS "q:$event:meta" cap)" = 1 ] || { echo "queue-service did not receive the event" >&2; exit 1; }
redis HSET "q:$event:meta" cap "$inside" >/dev/null

trap 'bash scripts/run.sh psp --reset >/dev/null' EXIT
bash scripts/run.sh psp --approval-rate 1 >/dev/null
bash scripts/run.sh demo play --event "$event" --people "$people" --pace "$pace"
