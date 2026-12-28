# Inventario para la entrega final

Fecha: 2026-12-28. Fuentes comparadas:

- **TicketGuard local** (`D:\claude-code\ticketguard`, rama `salas-con-forma`, commit `085722d`): queue,
  reservation, payment, psp-sim, auth, libs comunes, contratos, deploy en dos stacks, web-client, pruebas de carga.
- **Repo del grupo** (`git.timewire.fr/torineos/Microservices_tickets`):
  - `main` (`86f7ae9`): auth, profile, payment, psp-sim en la raíz, `docker-compose.yml`, CI en Drone.
  - `feat/catalog-service` (`88407fc`, Tzyy Shyuan Yang): catalog-service.
  - `p4-services` (`12fdf9d`, mike): profile-service actualizado, web-client propio, seed de 500 usuarios.
  - `infra` (`8b33655`, torineos): compose de desarrollo con postgres/rabbitmq/redis compartidos.
  - `feat/queue` (`7b8429f`): versión antigua del trabajo local. Queda reemplazada por `salas-con-forma`.
  - `torineos-patch-1`: solo cambios al README.

Criterio: el enunciado (`Project_01_Microservices_Reservations.pdf`) y el SAD (el mismo PDF en los dos repos;
`docs/SAD.md` del grupo es su versión en markdown), más las reglas de `CLAUDE.md`.

## 1. Servicios repetidos: cuál se conserva

| Servicio | Versión local | Versión del grupo | Se conserva |
|---|---|---|---|
| payment-service | `Idempotency-Key` en cabecera = `order_id`; token de servicio firmado con `aud` y `scope`; resultado incierto con reconciliación; outbox y consumidor con reintentos 1 s/5 s/30 s y DLQ; pruebas contra PostgreSQL | Clave de idempotencia en el body; "consultar y luego insertar" (dos cobros simultáneos con la misma clave llaman dos veces al PSP y el segundo falla con 500); un timeout del PSP devuelve 503 sin registrar el pago; refund y `processed_messages` en transacciones separadas; sin reintentos escalonados | **Local** |
| psp-sim | Idempotente por `reference`; fallos inyectables (`normal`/`slow`/`down`); el cobro avanza aunque el cliente cuelgue (permite probar la incertidumbre) | Aprobación aleatoria con retraso, sin idempotencia ni fallos inyectables | **Local** |
| auth-service | RS256 con JWKS publicado; refresh opaco con rotación; límites de intentos; publica `user.registered` por outbox; métricas | HS256 con secreto compartido; JWKS vacío; mismas rutas `/v1/auth/*`; outbox propio | **Local** |

Lo que sí conviene revisar del grupo antes de descartarlo: la prueba `auth-service/tests/test_auth.py`
(por si cubre algún caso que la local no tenga) y la tabla de refunds parciales por `ticket_id` de payment.

## 2. Servicios únicos del grupo: se incorporan

| Servicio | Origen | Estado | Qué hace falta para conectarlo |
|---|---|---|---|
| catalog-service | `feat/catalog-service` | Rutas públicas `/v1/cities`, `/v1/events`, `/v1/events/{id}/availability`, `.../seatmap`; rutas de gestor `/v1/manager/*`; consume `availability.changed/snapshot` hacia Redis | Ver §3: sus mensajes `event.published` y `event.status_changed` **no cumplen** los contratos y reservation no podría crear los asientos |
| profile-service | `p4-services` (más nuevo que `main`) | Perfil, amigos, solicitudes; consume `user.registered`; publica `friendship.created/removed` por outbox | Encaja con los contratos (§3). Le faltan reintentos escalonados en el consumidor y declarar sus colas en `definitions.json` |

Con catalog y profile reales se retiran los stubs `scripts/catalog.py` y `scripts/profile_stub.py`.
Conviene conservarlos solo para pruebas aisladas, como dice `CLAUDE.md`.

## 3. Puntos de contacto: cómo funcionaba cada lado y qué se rompe al unirlos

| Conexión | Productor → consumidor | Compatible | Detalle |
|---|---|---|---|
| `user.registered` | auth (local) → profile (grupo) | Sí | profile lee `data.user_id` y `data.email`; auth local los envía |
| `friendship.created/removed` | profile (grupo) → reservation (local) | Sí | Mismos campos (`user_id`, `friend_id`, `since`). El sobre del grupo usa `schema_version: "1"` en texto, sin `correlation_id` y con `+00:00` en lugar de `Z`; el `Envelope` local lo acepta (pydantic convierte, `correlation_id` tiene valor por defecto), pero incumple el JSON Schema, así que conviene corregirlo |
| `event.published` | catalog (grupo) → queue y reservation (local) | **No** | Falta `owner_id`; las zonas van como `{zone_id, rows_count, seats_per_row}` y el contrato pide `{zone_id, price, rows}`; no lleva `venue_class` ni las salas con forma (cónicas y elípticas) |
| `event.status_changed` | catalog → queue y reservation | **No** | Envía `old_status/new_status`; el contrato pide `status` y `sale_opens_at` |
| `availability.changed/snapshot` | reservation (local) → catalog (grupo) | Sí | catalog usa `zone_id`, `available`, `held`, `sold`, `version`; descarta versiones viejas |
| JWT de usuario | auth (local) → catalog (grupo) | Con configuración | catalog verifica HS256 por defecto y su `jwks_url` apunta a profile-service. Con auth local hay que poner `JWT_ALGORITHM=RS256` y `JWKS_URL=http://auth-service:8000/.well-known/jwks.json` |
| JWT de usuario | auth (local) → profile (grupo) | Sí | profile no verifica la firma (igual que la demo local, SAD 4.5) y lee `sub` y `role` |
| Publicación de catalog | catalog → RabbitMQ | Débil | Publica directo, sin outbox, y **traga la excepción** si RabbitMQ no está: el evento se pierde y el concierto nunca llega a queue/reservation. Incumple "productores con outbox" |
| Consumidor de catalog | RabbitMQ → catalog | Débil | Sin `processed_messages` ni DLQ (la versión monotónica evita el daño) y, si RabbitMQ no está al arrancar, el bucle termina en silencio y no vuelve a consumir |
| Mapa de asientos | catalog `/v1/events/{id}/zones/{z}/seatmap` y reservation | Revisar | Según el SAD, los asientos son de reservation; hay que decidir qué ruta usa el cliente y que el gateway no tenga dos dueños para la misma ruta |

## 4. Infraestructura, cliente y CI

| Pieza | Local | Grupo | Propuesta |
|---|---|---|---|
| Despliegue | `deploy/platform` + `deploy/event`, una base por servicio, redes privadas, Traefik, observabilidad | `main`: un `docker-compose.yml` plano. `infra`: un postgres compartido con puerto 5432 publicado, imágenes `latest`, Traefik con API insegura | **Local**. `infra` contradice el SAD (base compartida, puertos expuestos). Añadir catalog_db, redis-cache, profile_db y sus servicios a `deploy/platform` |
| Web client | nginx, cuentas reales, fila, mapa de asientos, checkout, mis tickets | `p4-services`: servidor Python con fachadas `demo-checkout` que **saltan reservation** y llaman a payment con el token de servicio; pantallas de perfil y amigos; consola de operador | **Local** como base; llevar a ella las pantallas de perfil y amigos y la consola de operador, contra las rutas reales del gateway |
| CI | No hay | Drone (`.drone.yml`) solo para auth/profile/payment/psp-sim del grupo | El enunciado exige CI. Al pasar a GitHub: GitHub Actions con pruebas por servicio y construcción de imágenes |
| Seed | `scripts/seed.py`, `seeder.py`, salas con forma | `p4-services/scripts/seed.py`: 500 usuarios con perfiles y amistades | Unificar: usuarios del grupo y eventos locales |

## 5. Propuesta de armado en `entrega-final`

1. Base: el árbol de `salas-con-forma`, conservando su historia.
2. Traer catalog-service y profile-service a `services/`, **conservando la historia y la autoría** de
   cada compañero (el enunciado pide que cada uno explique su contribución).
3. Ajustar catalog al contrato de `event.published`/`event.status_changed` y pasarlo a outbox.
4. Añadir catalog y profile a `deploy/platform`, al gateway y a `definitions.json`.
5. Cliente web: incorporar las pantallas de perfil, amigos y operador.
6. CI en GitHub Actions.
7. Verificar: cada servicio con `/health/ready`, los hitos de `scripts/` y un recorrido completo
   registro → perfil → evento publicado por catalog → fila → hold → pago → ticket.

## 6. Integration result (2026-12-28)

Done in this folder (micro-ticket), verified with both stacks running:

- **catalog-service** (Tzyy's model and routes kept): moved onto `ticketguard-common` (outbox, consumer with
  retries and DLQ, RFC 9457 errors, health, metrics); venues store their seat layout (theater, auditorium, stadium)
  so `event.published` follows the contract; status machine with transitions; manager owns their events (404 for
  others, 403 for non-managers); availability cache in redis-cache with a monotonic version per zone; browsing
  works without Redis. 9 tests against PostgreSQL and Redis.
- **profile-service** (mike's rules and routes kept): moved onto `ticketguard-common`; envelopes follow the
  contract (`friendship.removed` now carries `since`); `user.registered` consumer with retries and DLQ; email rule
  aligned with auth-service. 12 tests.
- **Deploy**: catalog ×2 + catalog-db + redis-cache and profile + profile-db in `deploy/platform`, gateway routes,
  RabbitMQ queues, Prometheus targets, `.env.example`.
- **Seeder**: accounts (auth) → profiles and 30 friendships (profile) → 3 events created and published by the
  manager (catalog). reservation received exactly the published seats (713 / 1,539 / 4,368) and the 30 friendships.
- **Checks**: H0 and H6 pass; a purchase on a catalog-published event ends PAID with its ticket, and catalog's
  availability moves (reservation → availability.changed → catalog); a user token on `/v1/manager` gets 403.
- **Bug fixed from `salas-con-forma`**: the `purchases` rule in `api-gateway/routes.yaml` did not parse (extra
  indentation inside a `>-` block), so holds, orders, seat-map and beneficiaries answered 404 through the gateway.
- **CI**: `.github/workflows/ci.yml` runs every suite and builds every image.

### Still to do

Moved to [`docs/work-plan.md`](work-plan.md), with owners and order.
