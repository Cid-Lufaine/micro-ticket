#!/usr/bin/env bash
# Usage: ./deploy/down.sh [platform|event|all]. Keeps the volumes (data).
set -euo pipefail
cd "$(dirname "$0")/.."

stack="${1:-all}"
case "$stack" in
  platform|event) stacks="$stack" ;;
  all) stacks="event platform" ;;
  *) echo "Usage: $0 [platform|event|all]" >&2; exit 2 ;;
esac

for s in $stacks; do
  docker compose --env-file .env -f "deploy/$s/compose.yaml" down
done
