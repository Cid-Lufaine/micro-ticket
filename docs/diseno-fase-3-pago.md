# Diseño — Fase 3: checkout, pago y confirmación

## Checkout (`checkout.py`)

```
TX 1   clave → pase → validar → breaker → reserva ACTIVE→PAYING + orden PENDING_PAYMENT
HTTP   POST /internal/v1/payments, clave = order_id (1,2 s por intento, IMP-25; reintentos a 200 y 400 ms)
TX 2   settle() o PAYMENT_UNCERTAIN + respuesta idempotente
```

Ninguna transacción queda abierta durante el cobro. La respuesta se deriva del estado guardado: 200 solo si la
orden ya es PAID. Si la TX 2 falla, responde 202 y resuelven `payment.completed` o el reconciliador.

## Transacción de confirmación (`settlement.settle`)

Una sola ruta con tres disparadores: respuesta síncrona, `payment.completed` y reconciliador.

1. `SELECT admissions FOR NO KEY UPDATE` (mismo orden de bloqueos que la Fase 2).
2. **Puerta (I5):** `UPDATE reservations ... WHERE status = 'PAYING'`. 0 filas: otro decidió.
3. La orden cambia en la misma transacción; si no coincide con la reserva, se deshace todo.
4. SUCCEEDED: asientos HELD→SOLD, un ticket por beneficiario (índice único parcial por asiento), `ticket.issued`,
   `hold.closed (PAID)`, `availability_changes`. Los claims se conservan.
   FAILED: `closing.release`, la misma ruta que cancelar o expirar.
5. SUCCEEDED sin pasar la puerta: si la orden es PAID es el segundo aviso (I4); si se cerró sin venta, se
   anota `refund_status = REQUESTED` en esa transacción y una tarea llama a `refunds` hasta confirmarlo.

Orden de bloqueos: clave → pase → reserva → orden → claims → asientos.

## Circuit breaker (`breaker.py`)

En memoria, uno por instancia. 5 fallos en 10 s lo abren 30 s; después, una sola sonda.

- Cuenta **un fallo por checkout** sin resultado definitivo (S2 paso 3), no por intento. También PENDING y
  `psp_timeout`. Un rechazo es una respuesta normal.
- Se consulta antes de pasar a PAYING: con el breaker abierto, `503 payment_unavailable` y la retención sigue ACTIVE.
- Una sonda que no llega a llamar devuelve el turno.

## Reconciliador (`reconciler.py`), en las dos instancias

| Tarea | Cada | Qué hace |
|---|---|---|
| `check` | 10 s por orden | Consulta por clave. 404 → PAYMENT_FAILED. Recoge órdenes PENDING_PAYMENT huérfanas |
| `expire` | 0,5 s | Plazo agotado → EXPIRED_UNPAID. Separada para que payment lento no la retrase (M12) |
| `refund` | 1 s | Ejecuta los reembolsos anotados; reintento a los 5 s |

Las filas se toman con `SKIP LOCKED` y un plazo (`next_check_at`); la llamada HTTP va fuera de la transacción.

## payment-service y psp-sim

- `payments.order_id` es único; la fila PENDING se confirma antes de llamar a la pasarela. El medio de pago no
  se guarda: solo el hash del cuerpo.
- Timeout de 1 s: sin respuesta → PENDING (pudo cobrarse); 503 o conexión rechazada → FAILED `psp_timeout`
  (no se cobró). Una tarea pregunta por los PENDING con `GET /psp/charges/{reference}`.
- PENDING→final es un UPDATE condicional con `payment.completed` en el outbox.
- psp-sim fija retardo y resultado al llegar el cobro, que avanza aunque el cliente cuelgue.

## Verificación de H3

`bash scripts/verify_h3.sh`: caja negra por api-gateway con los 120 s reales; detiene y arranca payment-service.
