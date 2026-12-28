# Diseño — reservation-service (Fase 2: retención de asientos)

## Esquema

| Tabla | Clave | Notas |
|---|---|---|
| `events` | event_id | estado de venta, `sale_opens_at`; admite `status_changed` antes que `published` |
| `zones` | event_id, zone_id | `version` monótona de la disponibilidad |
| `seats` | event_id, seat_id | zona, fila, número, precio, FREE/HELD/SOLD; índice (event_id, zone_id, status) |
| `admissions` | pass_id | copia de `admission.*` (D1); ENDED es final aunque llegue antes que `granted` |
| `attempts` | event_id, user_id, pass_id | intentos fallidos del pase (R10, D4a) |
| `reservations` | id | único parcial (event_id, buyer_id) en ACTIVE/PAYING/CONFIRMED (I3) |
| `reservation_seats` | reservation_id, seat_id | beneficiario por asiento |
| `claims` | event_id, user_id | una persona, un asiento (I2) |
| `friend_links` | user_id < friend_id | una fila por pareja; gana el mensaje más reciente |
| `idempotency_keys` | user_id, key | hash del cuerpo y respuesta; 24 h |
| `availability_changes` | id | zonas pendientes de publicar (IMP-16) |

## Transacción de retención (READ COMMITTED)

1. INSERT en `idempotency_keys`: dos peticiones con la misma clave esperan una a la otra.
2. Comparar `X-Event-ID`.
3. `SELECT admissions FOR NO KEY UPDATE`; después, intentos, primera retención y hora del servidor.
4. Estado de venta. 5. Contigüidad. 6. Beneficiarios.
7. INSERT reserva `ON CONFLICT DO NOTHING` (I3) → INSERT claims ordenados (I2) → un `UPDATE seats` sobre
   los asientos libres, todo o nada (I1) → `reservation_seats`, `availability_changes`,
   outbox `hold.created`, respuesta idempotente. Cualquier error deshace todo.

## Transacción de cierre (cancelar, expirar; Fase 3: pago)

Pase `FOR NO KEY UPDATE` → UPDATE condicional de la reserva (I5) → intentos → borrar claims → liberar
asientos → `availability_changes` y `hold.closed`.

El bloqueo del pase impide que una petición que leyó `attempts = 2` retenga después del tercer cierre.

## Orden de bloqueos

clave → pase → reserva → claims (por usuario) → asientos (por id). El cierre nunca espera por claims ni
asientos (los suyos no son de nadie más) y el barrido usa `SKIP LOCKED`, así que no hay ciclos. Un asiento que
no está libre no se bloquea: el perdedor recibe 409 en cuanto confirma el ganador.

## Tareas de fondo (las dos instancias)

| Tarea | Coordinación |
|---|---|
| Barrido de expiración, ≤ 5 s | `SKIP LOCKED`, lotes de 100 hasta vaciar |
| Disponibilidad, 1 s; snapshot al arrancar | bloqueo consultivo |
| Relay del outbox y consumidor | `SKIP LOCKED`; `processed_messages` |

Conexiones por instancia (20 en total, SAD 4.4): 15 para la API y 5 para las tareas de fondo.

## Verificación de H2

`bash scripts/verify_h2.sh`: caja negra por api-gateway y RabbitMQ con tiempos reducidos por configuración
(los restaura al terminar) y, al final, `tests/invariants/holds.sql`.
