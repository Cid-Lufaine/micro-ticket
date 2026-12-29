#!/usr/bin/env bash
# Deletes all the data of both stacks (volumes) and starts them again: the seeder creates the test accounts
# and the events with dates relative to this start. Usage: bash deploy/reset-data.sh [-y]
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "${1:-}" != -y ]; then
  read -r -p "Every account, purchase and event will be deleted. Continue? [y/N] " answer
  [ "$answer" = y ] || [ "$answer" = Y ] || exit 0
fi
for s in event platform; do
  docker compose --progress quiet --env-file .env -f "deploy/$s/compose.yaml" down -v
done
bash deploy/up.sh
docker wait ticketguard-platform-seeder-1 >/dev/null
docker logs ticketguard-platform-seeder-1
