# Diseño — queue-service (Fase 1)

Principios: cada transición es **un** script Lua que cambia el estado y escribe en `q:outbox` (D2); el único
reloj es `TIME` de Redis; nada se guarda dos veces si puede derivarse (el contador de pases es `SCARD`).

## Claves (`q:<evento>:`)

| Clave | Tipo | Contenido |
|---|---|---|
| `meta` | hash | capacity, max_entries, rate, cap, sale_status, sale_at, opens_before, seq, tokens, tokens_at y fechas de los últimos mensajes aplicados |
| `waiting` | zset | usuario → secuencia de llegada |
| `entry:<usuario>` | hash | entrada actual; 24 h de vida tras el estado final |
| `admitted` | set | usuarios con pase activo |
| `inactive` | zset | usuario → `inactive_expires_at + margen`; sale con la primera retención |
| `recent` | zset | admisiones del último segundo |
| `expired:<pase>` | string | pase vencido por inactividad (24 h); distingue un `hold.created` tardío |

Globales: `q:events`, `q:outbox`, `q:admission:lock`, `processed_messages:*`.

Estado de la fila, calculado en cada script (sin temporizadores): `CLOSED` antes de `sale_at − 15 min` o con
CANCELLED/CLOSED; `PAUSED`; `ADMITTING` con ON_SALE y `sale_at` alcanzada; si no, `OPEN`.

## Scripts (`services/queue-service/app/lua`)

| Script | Efecto atómico |
|---|---|
| `join` | entrada activa → la misma; desconocido; no abierta; llena; alta al final; paso directo si no había nadie esperando |
| `leave` | WAITING→LEFT; ADMITTED→DONE + `admission.ended (LEFT)`; repetible |
| `published`, `status` | dedup; descartan por `occurred_at` lo más viejo que lo aplicado; CANCELLED/CLOSED son finales |
| `hold` | dedup; D6; `created` de un pase vencido → `late_hold_created_total`; `created` detiene la inactividad; `closed` con PAID o 3 intentos → DONE + `admission.ended` |
| `tick` | verifica y renueva el lock; vence inactivos; vacía por lotes un evento terminado; admite |

`admit` (en `common.lua`, compartida por `tick` y `join`):
`n = min(⌊tokens⌋, tasa − admitidos en el último segundo, tope − SCARD admitted)`, con `ZPOPMIN` (orden de llegada).

El `event_id` de cada mensaje se deriva con SHA-1 del pase y el tipo: un pase se concede y termina una sola vez.

## Worker

Tick de 100 ms por evento de `q:events`. Lock con token aleatorio y TTL de 3 s; el propio `tick` comprueba
el token, así que un worker colgado que despierta no admite a nadie. Aunque hubiera dos, la tasa y el
tope se comprueban dentro del script.

## Límites aceptados

- Un `hold.created` tardío puede dejar más retenciones activas que el tope (LIM-1); lo mide `late_hold_created_total`.
- Una entrada anterior del mismo usuario (D5) responde 404: solo se conserva la actual.
- Las claves se derivan dentro del script: exige una sola instancia de Redis (ADR-03).
- Un cambio de `ADMISSION_RATE_PER_SEC` o del tope se aplica a un evento al recibir otro `event.published`.

## Verificación de H1

`bash scripts/run.sh verify-h1`: caja negra por api-gateway y RabbitMQ (no lee Redis).
