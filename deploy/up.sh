#!/usr/bin/env bash
# Uso (Git Bash o Linux): ./deploy/up.sh [platform|event|all]
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "Falta .env: cp .env.example .env y cambia los valores change-me" >&2
  exit 1
fi

stack="${1:-all}"
case "$stack" in
  platform|event) stacks="$stack" ;;
  all) stacks="platform event" ;;
  *) echo "Uso: $0 [platform|event|all]" >&2; exit 2 ;;
esac

# Red compartida por los dos stacks (TB5); ninguno es su dueño.
docker network inspect ticketguard-link >/dev/null 2>&1 || docker network create ticketguard-link >/dev/null

for s in $stacks; do
  docker compose --env-file .env -f "deploy/$s/compose.yaml" up -d --build --wait --wait-timeout 180
done
