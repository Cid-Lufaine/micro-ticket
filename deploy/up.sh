#!/usr/bin/env bash
# Usage (Git Bash or Linux): ./deploy/up.sh [platform|event|all]
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "There is no .env: cp .env.example .env and change the change-me values" >&2
  exit 1
fi

stack="${1:-all}"
case "$stack" in
  platform|event) stacks="$stack" ;;
  all) stacks="platform event" ;;
  *) echo "Usage: $0 [platform|event|all]" >&2; exit 2 ;;
esac

# Network shared by both stacks (TB5); neither owns it.
docker network inspect ticketguard-link >/dev/null 2>&1 || docker network create ticketguard-link >/dev/null

for s in $stacks; do
  docker compose --env-file .env -f "deploy/$s/compose.yaml" up -d --build --wait --wait-timeout 180
done
