#!/usr/bin/env bash
# Creates a test event, choosing when the queue opens and when the sale starts.
# Usage: bash scripts/new-event.sh <queue_sec> <sale_sec> [city]
#   bash scripts/new-event.sh 0 3600      queue open now, sale in 1 h
#   bash scripts/new-event.sh 60 300      queue in 1 min, sale in 5 min
set -euo pipefail
cd "$(dirname "$0")/.."

if [ $# -lt 2 ] || ! [[ "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9]+$ ]]; then
  echo "Usage: $0 <queue_sec> <sale_sec> [city]   (seconds from now, queue_sec <= sale_sec)" >&2
  exit 2
fi
if [ "$1" -gt "$2" ]; then
  echo "The queue cannot open after the sale: queue_sec ($1) > sale_sec ($2)" >&2
  exit 2
fi

exec bash scripts/run.sh seeder event --queue-in "$1" --opens-in "$2" --city "${3:-GDL}"
