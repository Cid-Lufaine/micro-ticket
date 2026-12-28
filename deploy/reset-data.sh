#!/usr/bin/env bash
# Borra todos los datos de los dos stacks (volúmenes) y los vuelve a levantar: el seeder crea las cuentas de
# prueba y los eventos con fechas relativas a este arranque. Uso: bash deploy/reset-data.sh [-y]
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "${1:-}" != -y ]; then
  read -r -p "Se borrarán todas las cuentas, compras y eventos. ¿Continuar? [s/N] " answer
  [ "$answer" = s ] || [ "$answer" = S ] || exit 0
fi
for s in event platform; do
  docker compose --progress quiet --env-file .env -f "deploy/$s/compose.yaml" down -v
done
bash deploy/up.sh
docker wait ticketguard-platform-seeder-1 >/dev/null
docker logs ticketguard-platform-seeder-1
