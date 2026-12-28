# Plan de trabajo — Venta de tickets y fila virtual (TicketGuard)

Basado en el *Software Architecture Document v1.5* (`docs/SAD-v1.5.pdf`) y en las decisiones de
`docs/decisiones-fila-venta.md`. Cubre el recorrido completo desde que el usuario entra a la fila de
espera de un evento hasta que recibe sus tickets nominativos.

---

## 1. Partes del SAD que corresponden a esta sección

### 1.1 Servicios e infraestructura

| Componente | Papel en esta sección | Referencias en el SAD |
|---|---|---|
| **queue-service** + redis-queue (AOF) | Fila virtual, admisión con tasa y tope, pase de admisión | 2.2, R8, R10, ADR-03, 4.4 |
| **reservation-service** + reservation_db (stack de evento) | Inventario por asiento, retención (hold) de 10 min, beneficiarios, checkout, confirmación, tickets, expiración, reconciliación | 2.2, 2.3, R3, R6, R7, R9–R11, ADR-01, 02, 07, 08 |
| **payment-service** + payment_db | Cobro simulado idempotente, consulta por clave, reembolso por pago tardío | 2.2, 3.2, ADR-07 |
| **psp-sim** | Pasarela simulada 70 % aprobado / 30 % rechazado, retardo 100–500 ms, fallos inyectables | 3.2 |
| **rabbitmq** + outbox / processed_messages | Eventos asíncronos con entrega al menos una vez | 3.4, ADR-06 |
| **api-gateway** y **event gateway** (Traefik) | Rutas `/v1/queues` → queue; `/v1/holds`, `/v1/orders`, `/v1/tickets/{id}` por `X-Event-ID` → stack de evento; límite por cuenta | 2.4, 4.2, ADR-13 |

### 1.2 Casos de uso
UC07 Unirse a la fila · UC08 Consultar estado / salir · UC09 Seleccionar y retener asientos · UC10 Asignar amigos · UC11 Pagar · UC12 Consultar orden · UC13 Ver mis tickets · UC15 Cancelar hold · UC21 Expirar holds (job) · UC22 Reconciliar pagos inciertos (job).

### 1.3 Reglas e invariantes
- **Reglas:** R2 (solo cuentas verificadas), R3 (1 ticket por persona y evento), R6 (beneficiarios), R7 (1–6 asientos contiguos, todo o nada), R8 (fila), R9 (hold 10 min, +120 s pagando), R10 (3 intentos fallidos), R11 (venta solo con pago exitoso).
- **Invariantes:** I1 (estado único de asiento), I2 (tabla `claims`), I3 (1 reserva activa por comprador), I4 (un pago confirma una sola vez), I5 (la reserva sale de ACTIVE/PAYING exactamente una vez).
- **Máquinas de estado (2.3):** Seat, Reservation, Order, Payment, Ticket, Queue entry, Attempts.

### 1.4 Contratos
- **API (3.2):** `POST/GET/DELETE /v1/queues/{eventId}/entries[/{id}]`; `POST/GET/DELETE /v1/holds`, `POST /v1/holds/{id}/checkout`, `GET /v1/orders/{id}`, `GET /v1/tickets`; `/internal/v1/payments*`; `/psp/charges`, `/psp/admin/faults`.
- **Convenciones (3.1):** `Idempotency-Key` (24 h), `X-Admission-Pass`, `X-Event-ID`, errores RFC 9457, 429/503 con `Retry-After`, `503 queue_full`.
- **Mensajes (3.4 + decisiones):** consume `event.published`, `event.status_changed`, `friendship.*`; produce/consume `admission.granted`, `admission.ended`, `hold.created`, `hold.closed`, `payment.completed`, `availability.changed`, `availability.snapshot`, `ticket.issued`.

### 1.5 Secuencias, objetivos y experimentos
- **Secuencias:** S1 (flujo exitoso), S2 (pago incierto), S3 (último asiento + respuesta perdida), S5 (pago rechazado y 3 intentos); de S4 solo los casos de reservation, payment y queue caídos.
- **Objetivos:** M2, M3, M5, M6, M8, M12, M14, M15, M16, M17.
- **Experimentos:** E1, E2 (fases de fila y holds), E3 (a, b, d), E6.

### 1.6 Fuera de esta sección (solo se simulan o consumen)
Catálogo y caché de disponibilidad (solo se le publica `availability.*`), auth (solo se lee el JWT), profile (solo se consumen `friendship.*`), cancelación de ticket (UC14), cancelación de evento (UC19, salvo reaccionar a `CANCELLED`), panel de manager y consolidación del evento (contexto real).

---

## 2. Decisiones

Las contradicciones del SAD están resueltas en `docs/decisiones-fila-venta.md` (D1–D6). Resumen:
queue publica `admission.*` (D1); outbox en Redis Stream (D2); el tope cuenta pases activos (D3);
reservation corta el pase al 3.er intento y se usa `hold.created` + `inactive_expires_at` como fecha
límite común (D4); una entrada activa por usuario, reingreso al final desde un estado final (D5);
`hold.*` lleva `pass_id` y queue solo aplica los del pase vigente (D6).

---

## 3. Plan por fases

Las fases 1 y 2 se pueden desarrollar en paralelo una vez cerrada la fase 0. Cada fase termina con un hito verificable.

### Fase 0 — Base común y contratos
**Objetivo:** que nadie quede bloqueado por otro servicio ni por otra sección del proyecto.

- [x] OpenAPI 3.1 en `contracts/openapi/ticketguard-v1.yaml` con las rutas de queue, reservation y payment (si el equipo ya tiene el archivo del SAD, partir de él y validar contra 3.2 y las decisiones).
- [x] Esquemas JSON versionados de los mensajes (sobre común + `data`) en `contracts/events/`.
- [x] Librería compartida `libs/ticketguard-common`: lectura del payload JWT (user_id, role, verified, exp), errores problem+json, middleware `X-Request-ID`/`correlation_id`, logs JSON, métricas Prometheus, outbox relay y consumidor con `processed_messages` + reintentos 1 s/5 s/30 s + DLQ.
- [x] Esqueleto de Compose: stack *platform* (rabbitmq, redis-queue, queue-service, payment-service, payment_db, psp-sim, api-gateway) y stack *event* (event gateway, reservation-service ×2, reservation_db), redes `app`, `event`, `link` y redes de datos privadas.
- [x] **Stubs** de las otras secciones: script que publica `event.published` (layout con zonas, filas, asientos y precios; `sale_opens_at`) y `friendship.created` (con `since` > 24 h antes de la apertura); generador de JWT de prueba.
- [x] Seed mínimo: 1 evento clase C (1 000 asientos), 1 evento clase B (5 000), usuarios con amigos.

**Hito H0 (verificado con `scripts/verify_h0.sh`):** `docker compose up` de ambos stacks con health checks en verde; un mensaje de stub atraviesa rabbitmq y queda registrado en `processed_messages`.

### Fase 1 — queue-service (fila virtual)
**Modelo en Redis (por evento):**
- `q:{event}:meta` (hash): capacidad, `max_entries = 3×capacidad`, estado (CLOSED/OPEN/ADMITTING/PAUSED), tasa y tope.
- `q:{event}:waiting` (sorted set): score = secuencia de llegada.
- `q:{event}:entry:{user}` (hash): entry_id, estado, posición inicial, joined_at, pass_id, inactive_expires_at, first_hold_seen.
- `q:{event}:admitted` (set) y contador de pases activos.
- `q:outbox` (stream) para los eventos publicados (D2).

**Tareas:**
- [x] Consumir `event.published` (prepara la fila; abre 15 min antes de `sale_opens_at`, configurable) y `event.status_changed` (ON_SALE inicia admisión, PAUSED la detiene, CANCELLED cierra la fila y termina todos los pases).
- [x] `POST /v1/queues/{eventId}/entries`: script Lua atómico. Si ya existe una entrada activa → 200 con la misma entrada (refresco u otro dispositivo); desde un estado final → nueva entrada al final (D5); si se alcanzó `3×capacidad` → `503 queue_full` con `Retry-After`; si la fila no está abierta → `409 queue_not_open`; si no → 202 con `entry_id`, `position`, `poll_after`. Paso directo si no hay nadie esperando. Rechazar cuentas sin `verified` (R2).
- [x] `GET .../entries/{id}`: posición (`ZRANK`), estado y `poll_after` adaptativo de 2 a 10 s (más largo cuanto más lejos); con ADMITTED incluye `admission_pass` y su expiración. 404 si no es el dueño.
- [x] `DELETE .../entries/{id}`: WAITING→LEFT o ADMITTED→DONE; publica `admission.ended (LEFT)`.
- [x] **Worker de admisión** (una sola instancia activa, con lock en Redis): cada tick admite `min(tasa×Δt, tope − pases_activos)` usuarios del frente (D3); genera pase opaco (aleatorio de 128 bits, ligado a usuario+evento); publica `admission.granted` con `inactive_expires_at`.
- [x] Consumir `hold.created` (solo del pase vigente, D6): marca el pase en uso y detiene el temporizador de inactividad (D4b).
- [x] Expiración por inactividad: ADMITTED sin `hold.created` en `inactive_expires_at + 30 s` → EXPIRED, `admission.ended (INACTIVE)`.
- [x] Consumir `hold.closed` (ignorar si `pass_id` no es el vigente, D6): con PAID o `attempts = 3` → DONE y `admission.ended`; en otro caso, el pase sigue vigente.
- [x] Outbox sobre Redis Stream + relay (D2).
- [x] Página estática "la fila está llena, inténtalo en unos minutos" (`/queue-full.html`, nginx detrás de Traefik).
- [x] Métricas: `queue_length`, `queue_full_total`, `admitted_users`, tasa real de admisión.

**Hito H1 (verificado con `bash scripts/run.sh verify-h1`):** con 3 000 usuarios simulados en un evento clase C, nadie tiene dos entradas, la posición se conserva al refrescar, la admisión nunca supera tasa ni tope y el usuario 3 001 recibe `queue_full` (M14, M15).

### Fase 2 — reservation-service: retención de asientos
**Esquema (Alembic):** `events` (layout, owner, estado de venta, sale_opens_at), `seats` (PK event_id, seat_id; zona, fila, número, estado, precio), `reservations` (estado, buyer_id, pass_id, expires_at, total; índice único parcial `(event_id, buyer_id)` en ACTIVE/PAYING/CONFIRMED → I3), `reservation_seats` (seat_id, beneficiary_id), `claims` (PK event_id, user_id → I2), `attempts` (PK event_id, user_id, pass_id; count), `admissions` (pass_id, user, event, inactive_expires_at, estado), `friend_links` (user, friend, since), `idempotency_keys` (key, hash del body, respuesta, 24 h), `outbox`, `processed_messages`.

**Tareas:**
- [x] Consumidores: `event.published` (crea asientos de forma idempotente), `event.status_changed`, `friendship.created/removed`, `admission.granted/ended`.
- [x] `POST /v1/holds`, en este orden exacto:
  1. Idempotencia: misma clave y mismo body → respuesta original con `Idempotent-Replayed: true`; clave igual con body distinto → `422 idempotency_key_reuse`.
  2. `X-Event-ID` coincide con el body (`422 event_mismatch`).
  3. Pase válido en `admissions` (`403 invalid_admission_pass`; `admission_not_ready` si aún no llegó el evento; `admission_expired` si es la primera retención y pasó `inactive_expires_at`; `attempts_exhausted` si `attempts = 3`).
  4. Venta en ON_SALE (`409 sale_not_open`).
  5. 1–6 asientos, misma zona y fila, contiguos (`422 seats_not_contiguous`).
  6. Cada beneficiario es el comprador o un amigo con `since ≤ sale_opens_at − 24 h` (`422 invalid_beneficiary`).
  7. **Una transacción:** INSERT reserva (si choca con I3 → 200 con la reserva existente, o `409 already_has_ticket` si está confirmada) → INSERT `claims` por beneficiario (`409 beneficiary_already_has_ticket`) → `UPDATE seats SET status='HELD' WHERE event_id=? AND seat_id IN (...) AND status='FREE'`; si filas afectadas ≠ N → ROLLBACK y `409 seats_unavailable` → outbox `availability.changed` y `hold.created` → guardar respuesta idempotente. `lock_timeout` 500 ms, `statement_timeout` 2 s.
- [x] `GET /v1/holds/{id}` y `GET /v1/holds?event_id=&status=active` (recuperación tras respuesta perdida, S3).
- [x] `DELETE /v1/holds/{id}`: ACTIVE→CANCELLED, libera asientos y claims, suma un intento, `hold.closed (CANCELLED_BY_USER)`.
- [x] **Barrido de expiración** cada ≤ 5 s: `SELECT ... FOR UPDATE SKIP LOCKED` sobre ACTIVE vencidas → EXPIRED con UPDATE condicional (I5), libera, suma intento, `hold.closed (EXPIRED)`.
- [x] Contador de intentos (R10, D4a): solo cuentan EXPIRED, CANCELLED_BY_USER y PAYMENT_DECLINED; al llegar a 3 el pase queda inválido localmente en la misma transacción.
- [x] Publicación de disponibilidad: `availability.changed` agrupado por zona cada 1 s con `version` monótona; `availability.snapshot` al arrancar.
- [x] Fallo de la retención en sí (timeout, 5xx propio): rollback total y no cuenta como intento (R9).

**Hito H2 (verificado con `bash scripts/verify_h2.sh`):** 200 peticiones simultáneas por el mismo bloque de 6 → exactamente un 201; 200 peticiones aleatorias sobre 10 asientos libres → sin solapamiento; reintentos con la misma clave → una sola reserva (M5, M6; E1 a, b, c). Asientos libres ≤ 15 s tras expirar (M8).

### Fase 3 — Checkout, pago y confirmación
**psp-sim**
- [x] `POST /psp/charges`: retardo aleatorio 100–500 ms, 70 % aprobado / 30 % rechazado.
- [x] `POST /psp/admin/faults`: rango de retardo, tasa de aprobación, modos lento y caído.

**payment-service**
- [x] Tabla `payments` con clave de idempotencia única (`order_id`); `POST /internal/v1/payments` (201 nuevo, 200 repetido), adaptador con timeout 1 s → FAILED `psp_timeout` o PENDING.
- [x] `GET /internal/v1/payments/{id}` y `?idempotency_key=` (404 si no existe).
- [x] `POST /internal/v1/payments/{id}/refunds` idempotente.
- [x] Outbox `payment.completed`; token de servicio con scope `payments:write`.

**reservation-service: checkout**
- [x] `POST /v1/holds/{id}/checkout` (con `Idempotency-Key`): ACTIVE→PAYING, `expires_at` + máx. 120 s, orden PENDING_PAYMENT.
- [x] Llamada a payment: timeout 1,2 s (IMP-25), 2 reintentos (200 ms y 400 ms) con la misma clave; circuit breaker (abre con 5 fallos en 10 s, 30 s abierto, 1 sonda) → `503 payment_unavailable`.
- [x] Resultados: SUCCEEDED → confirmación → 200 PAID; FAILED (declined) → PAYMENT_DECLINED, libera asientos y claims, suma intento, `hold.closed`, `402 payment_declined` con `attempts_left`; sin respuesta → PAYMENT_UNCERTAIN, asientos siguen HELD, `202` con `retry_after: 5`.
- [x] **Transacción de confirmación** (disparada por la respuesta síncrona o por `payment.completed`, la primera que llegue; la segunda se descarta por I4): HELD→SOLD, un ticket por beneficiario (índice único parcial del ticket activo por asiento), reserva CONFIRMED, orden PAID, outbox `ticket.issued`, `hold.closed (PAID)` y `availability.changed`.
- [x] **Reconciliador** cada 10 s durante máx. 120 s: consulta por `idempotency_key` → PAID / PAYMENT_FAILED / EXPIRED_UNPAID (libera asientos).
- [x] Compensación: un éxito que llega sobre una orden EXPIRED_UNPAID → reembolso idempotente (S2 paso 7).
- [x] `GET /v1/orders/{id}` (nunca muestra éxito antes de PAID) y `GET /v1/tickets?role=holder|buyer`.

**Hito H3 (verificado con `bash scripts/verify_h3.sh`):** flujo S1 completo; pagos rechazados repetidos devuelven al usuario al final de la fila en el 3.er intento (S5, E6); con psp-sim lento la orden queda en UNCERTAIN y se resuelve en ≤ 120 s, con reembolso del éxito tardío (S2, M12, E3 a).

### Fase 4 — Integración en el borde y cliente web
- [x] api-gateway: `/v1/queues` → queue-service; `/v1/holds`, `/v1/orders`, `/v1/tickets/{id}` + `X-Event-ID` → event gateway por la red `link`; límite por cuenta más estricto en `POST /v1/holds`; health checks activos.
- [x] event gateway: balanceo round robin de reservation ×2, `503 service_unavailable` + `Retry-After: 10` sin backend sano.
- [x] `/health/live` y `/health/ready` en los tres servicios (reservation no depende del broker para estar *ready*).
- [x] Panel "Apertura de venta" en Grafana: `queue_length`, `admitted_users`, `holds_active`, `seats_sold`, `attempts_exhausted_total`, `breaker_state`, `outbox_lag`, `dlq_depth`, p95 por ruta.
- [x] Cliente web (HTML+JS sin framework): pantalla de espera con posición y polling según `poll_after`; mapa de asientos con selección de 1–6 contiguos y asignación a comprador o amigo; cuenta regresiva del hold; checkout; consulta de orden en estado incierto; "mis tickets".

**Hito H4 (verificado con `bash scripts/verify_h4.sh`):** un usuario real completa el flujo desde el navegador pasando por Traefik → api-gateway → event gateway; con reservation detenida, la compra responde 503 al instante (S4).

### Fase 5 — Validación y experimentos
- [x] Pruebas unitarias: contigüidad, validación de beneficiarios, máquinas de estado (transiciones ilegales rechazadas), cálculo de `poll_after`.
- [x] Pruebas de integración con PostgreSQL/Redis/RabbitMQ reales: duplicados de mensajes, orden invertido de eventos, reintentos idempotentes.
- [x] Consulta SQL de invariantes (asientos con > 1 ticket activo, personas con > 1 ticket por evento, SOLD > capacidad, HELD tras expirar).
- [x] Locust: **E1** (a–e), **E2** fases de fila y holds (1 000 polls/s, 80 holds/s ofrecidos, 50 admitidos, 25 pagos/s; reservation ×1 y ×2; con y sin tope), **E3** (a, b, d), **E6** (hold reducido a 30 s).
- [x] Registro del entorno y resultados frente a M2, M3, M5, M6, M8, M12, M14–M17.

**Hito H5 (cumplido el 2026-12-07):** informe de resultados de esta sección listo para la entrega final (`docs/resultados-fase-5.md`).

### Fase 6 — auth-service y demo lista para usar
- [x] auth-service (UC03–UC05, SAD 3.2, 4.5, ADR-14): registro, login, refresh con rotación, recuperación y cambio de contraseña, `/.well-known/jwks.json`; Argon2id; access 15 min, refresh 7 días; `auth_db` propia en red privada; `user.registered` por outbox; correos al log; 429 en login y recuperación.
- [x] queue y reservation siguen leyendo el JWT sin verificar la firma; el generador de tokens queda para las pruebas de carga.
- [x] Cliente web: registro, inicio de sesión, recuperación y cambio de contraseña; renovación automática del access token; nombre y cierre de sesión en la cabecera; vuelta al login si vence el refresh.
- [x] Seeder automático (cuentas, gerente, amistades de 30 días, 3 eventos con aperturas relativas) y reinicio de datos.
- [x] `iniciar.cmd`, `detener.cmd`, `reiniciar-datos.cmd` y README.
- [x] M20: p95 de login ≤ 500 ms a 20 inicios de sesión/s (`bash tests/load/run.sh e20`): 134, 131 y 143 ms en 3 corridas.

**Hito H6 (verificado con `bash scripts/verify_h6.sh`):** desde el navegador, una cuenta nueva se registra y compra; la sesión se renueva sin interrumpir; una cuenta sin verificar no entra a la fila (R2).

---

## 4. Dependencias y paralelismo

```
H0 ──┬── Fase 1 (queue) ────────────┐
     └── Fase 2 (holds) ── Fase 3 ──┴── Fase 4 ── Fase 5
              (psp-sim y payment-service pueden empezar junto con la Fase 2)
```

| Frente | Contenido |
|---|---|
| A — Fila | Fase 1 completa, página de fila llena, pantalla de espera del cliente |
| B — Inventario y holds | Fase 2 completa, consulta SQL de invariantes, E1 a–c |
| C — Pago | psp-sim, payment-service, checkout, confirmación, reconciliador (Fase 3), E3 a |
| D — Plataforma e integración | Fase 0 (librería común, Compose, stubs, seed), gateways, observabilidad, cliente de asientos/checkout, Locust E2/E6 |

Puntos de sincronización: cierre de contratos (H0), integración queue↔reservation por `admission.*`, `hold.created` y `hold.closed` (antes de H2), integración reservation↔payment (H3).

## 5. Riesgos principales

| Riesgo | Mitigación |
|---|---|
| reservation_db como cuello de botella en holds (esperado en E2) | Tope de pases, `lock_timeout` corto, pool de 20 conexiones, índices en (event_id, status) |
| Carrera entre la llegada de `admission.granted` y el primer hold | `403 admission_not_ready` con reintento a 1 s |
| Pérdida del estado de redis-queue | AOF; límite aceptado en ADR-03; documentar el reingreso |
| Worker de admisión duplicado con varias instancias | Lock con expiración en Redis; una sola instancia en la demo |
| Mensajes fuera de orden | Confirmación idempotente por `order_id` y UPDATE condicional sobre el estado (I4, I5) |
