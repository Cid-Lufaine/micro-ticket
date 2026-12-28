#!/usr/bin/env bash
# Starts the development database viewer and prints a login link for every database.
# The passwords come from .env; the page is only reachable from this computer (127.0.0.1).
set -euo pipefail
cd "$(dirname "$0")/../.."
[ -f .env ] || { echo "No .env: start the platform first (iniciar.cmd or bash deploy/up.sh)."; exit 1; }
for n in ticketguard-platform_catalog_data ticketguard-event_reservation_data; do
  docker network inspect "$n" >/dev/null 2>&1 || { echo "Network $n missing: start both stacks first."; exit 1; }
done
docker compose --progress quiet --env-file .env -f deploy/dev-tools/compose.yaml up -d --wait
port=$(grep -E '^DB_VIEWER_PORT=' .env | cut -d= -f2 || true)
port=${port:-8081}
value() { grep -E "^$1=" .env | cut -d= -f2-; }
echo
echo "Database viewer: http://127.0.0.1:$port   (System: PostgreSQL; read-only use is recommended)"
echo
printf '%-12s %-62s %s\n' Database "Login link (server, user and database filled in)" Password
for s in auth catalog profile payment reservation; do
  up=$(echo "$s" | tr '[:lower:]' '[:upper:]')
  user=$(value "${up}_DB_USER")
  printf '%-12s %-62s %s\n' "$s" "http://127.0.0.1:$port/?pgsql=$s-db&username=$user&db=$s" "$(value "${up}_DB_PASSWORD")"
done
echo
echo "Stop it with: bash deploy/dev-tools/down.sh"
