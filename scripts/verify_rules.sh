#!/usr/bin/env bash
# Manager and cancellation rules on the running stacks (under 1 min): R12, R14, R15, UC01 and UC20.
# Creates its own event and cancels it at the end. Every charge is approved while it runs.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
compose() { docker compose --progress quiet --env-file .env -f "deploy/$1/compose.yaml" "${@:2}"; }
trap 'bash scripts/run.sh psp --reset >/dev/null' EXIT

bash scripts/run.sh psp --approval-rate 1 >/dev/null
compose platform --profile tools build -q e2e
E2E_OUT=rules compose platform --profile tools run --rm -T --no-deps e2e /e2e/rules.py </dev/null

# Verify K2: payment-service consumed both ticket.cancelled messages (R12 holder + R15 event) and refunded the payment.
order_id=$(tr -d '\r\n' < scripts/out/rules/order_id)
refund_ok=0
for _ in $(seq 1 15); do
  row=$(compose platform exec -T payment-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' <<SQL
SELECT p.status, p.amount_minor, COUNT(r.id), COALESCE(SUM(r.amount_minor), 0),
       COALESCE(string_agg(r.reason, ',' ORDER BY r.reason), '')
FROM payments p
LEFT JOIN refunds r ON r.payment_id = p.id
WHERE p.order_id = '${order_id}'
GROUP BY p.id;
SQL
)
  if [ "$row" = "REFUNDED|20000|2|20000|EVENT_CANCELLED,HOLDER_CANCELLED" ]; then
    refund_ok=1
    break
  fi
  sleep 1
done
[ "$refund_ok" -eq 1 ] || { echo "FAILED: payment-service refund check for order ${order_id}: got '${row:-none}'" >&2; exit 1; }
echo "OK  K2: payment-service refunded both cancelled tickets (HOLDER_CANCELLED + EVENT_CANCELLED)"

rows=$(compose event exec -T reservation-db sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -At' < tests/invariants/holds.sql)
[ -z "$rows" ] || { echo "FAILED: invariants broken:" >&2; echo "$rows" >&2; exit 1; }
echo "OK  tests/invariants/holds.sql: no violation"
