#!/usr/bin/env bash
# Uso: ./deploy/down.sh [platform|event|all]. Conserva los volúmenes (datos).
set -euo pipefail
cd "$(dirname "$0")/.."

stack="${1:-all}"
case "$stack" in
  platform|event) stacks="$stack" ;;
  all) stacks="event platform" ;;
  *) echo "Uso: $0 [platform|event|all]" >&2; exit 2 ;;
esac

for s in $stacks; do
  docker compose --env-file .env -f "deploy/$s/compose.yaml" down
done
