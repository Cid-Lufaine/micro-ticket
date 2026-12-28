#!/usr/bin/env bash
# Diagnóstico de POST /v1/holds: descompone el tiempo por petición, por sentencia y por contenedor.
# Uso: bash tests/load/diag/diag.sh <etiqueta> [plain]   (plain: sin instrumentar, solo carga y CPU)
# Resultados en tests/load/results/diag/<etiqueta>/. Restaura los servicios al terminar.
set -euo pipefail
cd "$(dirname "$0")/../../.."
export MSYS_NO_PATHCONV=1
out="tests/load/results/diag/$1"
mode="${2:-full}"
mkdir -p "$out"
event=(docker compose --progress quiet --env-file .env -f deploy/event/compose.yaml)
platform=(docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml --profile tools)
psql_at() { "${event[@]}" exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At -F "|"'; }
root=$(pwd -W 2>/dev/null || pwd)
restore() {
  [ -z "${watcher:-}" ] || kill "$watcher" 2>/dev/null || true
  jobs -p | xargs -r kill 2>/dev/null || true
  echo "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE query LIKE '%pg_stat_activity%' AND pid<>pg_backend_pid()" | psql_at >/dev/null 2>&1 || true
  docker rm -f ticketguard-cpu-sampler >/dev/null 2>&1 || true
  if [ "$mode" = full ]; then
    echo "DROP EXTENSION IF EXISTS pg_stat_statements" | psql_at >/dev/null || true
    "${event[@]}" up -d --wait --wait-timeout 120 reservation-db reservation-service
  fi
}
trap restore EXIT

if [ "$mode" = full ]; then
  "${event[@]}" -f tests/load/diag/override.yaml up -d --wait --wait-timeout 120 reservation-db reservation-service
  echo "CREATE EXTENSION IF NOT EXISTS pg_stat_statements; SELECT pg_stat_statements_reset()" | psql_at >/dev/null
fi
sleep 10 # health check del gateway
if [ "$mode" = full ]; then
  # En qué está cada conexión, cada 20 ms.
  psql_at >"$out/activity.txt" 2>/dev/null <<'SQL' &
SELECT extract(epoch from clock_timestamp()), state, coalesce(wait_event_type,'CPU'), coalesce(wait_event,'-'), left(regexp_replace(query,'\s+',' ','g'),60) FROM pg_stat_activity WHERE backend_type='client backend' AND pid<>pg_backend_pid() AND state<>'idle'
\watch i=0.02 c=15000
SQL
  watcher=$!
fi
bash tests/load/lib/cpu_sampler.sh start 0.1
"${platform[@]}" build -q tools >&2
"${platform[@]}" run --rm -T --no-deps -v "$root/tests/load/diag:/diag:ro" tools python /diag/burst.py </dev/null | tee "$out/client.jsonl"
bash tests/load/lib/cpu_sampler.sh stop "$out/cpu.txt"
if [ "$mode" = full ]; then
  for c in $("${event[@]}" ps -q reservation-service); do docker exec "$c" cat /tmp/diag.jsonl; done >"$out/app.jsonl"
  echo "SELECT calls, round(mean_exec_time::numeric,3), round(max_exec_time::numeric,2), round(mean_plan_time::numeric,3), round(total_exec_time::numeric), wal_bytes, left(regexp_replace(query,'\s+',' ','g'),90) FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 30" | psql_at >"$out/statements.txt"
fi
