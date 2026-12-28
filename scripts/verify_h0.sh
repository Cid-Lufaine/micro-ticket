#!/usr/bin/env bash
# Hito H0: ambos stacks sanos y un mensaje de stub registrado en processed_messages.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
fail() { echo "FALLO: $*" >&2; exit 1; }

for s in platform event; do
  # Servicios definidos frente a contenedores: ninguno puede faltar, estar caído o no sano.
  for svc in $(compose "$s" config --services | tr -d '\r'); do
    ids=$(compose "$s" ps -aq "$svc" | tr -d '\r')
    [ -n "$ids" ] || fail "$s/$svc no tiene contenedor"
    for id in $ids; do
      state=$(docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}sin-healthcheck{{end}}' "$id")
      case "$svc:$state" in
        *-migrate:"exited 0 "*) ;;
        *socket-proxy:"running 0 sin-healthcheck") ;;
        seeder:"exited 0 "*) ;;  # una sola vez al arrancar (Fase 6)
        *:"running 0 healthy") ;;
        *) fail "$s/$svc: $state" ;;
      esac
    done
  done
  echo "OK  stack $s sano"
done

out=$(bash scripts/run.sh catalog publish --name h0-check --venue-class C)
id=${out#*message_id=}; id=${id%% *}
[ ${#id} -eq 36 ] || fail "el stub no devolvió message_id: $out"
sql=0; red=0
for _ in $(seq 1 30); do
  sql=$(compose event exec -T reservation-db sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -Atc \"select count(*) from processed_messages where event_id='$id'\"" | tr -d '\r\n')
  red=$(compose platform exec -T redis-queue redis-cli exists "processed_messages:queue-service.events:$id" | tr -d '\r\n')
  if [ "$sql" = 1 ] && [ "$red" = 1 ]; then break; fi
  sleep 1
done
[ "$sql" = 1 ] || fail "el mensaje $id no está en processed_messages de reservation"
[ "$red" = 1 ] || fail "el mensaje $id no está registrado en queue-service"
echo "OK  mensaje $id registrado en reservation-service y queue-service"
echo "H0 verificado"
