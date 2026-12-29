#!/usr/bin/env bash
# SAD 4.6: un X-Request-ID se sigue en Loki desde api-gateway hasta payment y (por mensajes) queue. Consulta por Grafana.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
source scripts/signing-key.sh
id="logs-$(date +%s)-$RANDOM"
port=$(sed -n 's/^GRAFANA_PORT=//p' .env | tr -d '\r')
docker compose --progress quiet --env-file .env -f deploy/platform/compose.yaml --profile tools \
  run --rm -T --no-deps tools python logs_probe.py "$id" </dev/null
for _ in $(seq 20); do
  got=$(curl -sfG "http://127.0.0.1:${port:-3000}/api/datasources/proxy/uid/loki/loki/api/v1/query" \
    --data-urlencode "query=sum by (service) (count_over_time({stack=~\".+\"} |= \`$id\` [5m]))" || true)
  missing=""
  for s in api-gateway event-gateway reservation-service payment-service queue-service; do [[ $got == *"\"$s\""* ]] || missing="$missing $s"; done
  [ -z "$missing" ] && { echo "OK  $id aparece en api-gateway, event-gateway, reservation, payment y queue"; exit 0; }
  sleep 1
done
echo "FALLO: $id no aparece en:$missing. Respuesta: $got" >&2
exit 1
