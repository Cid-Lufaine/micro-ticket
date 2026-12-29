# Decisiones — Fila virtual y venta

Resuelven seis contradicciones u omisiones del SAD v1.5 sin añadir llamadas síncronas, almacenes compartidos ni
dependencias en tiempo real del camino de compra hacia queue-service.

Principios aplicados:
- **Un solo dueño por dato.** Cada dato lo escribe un único servicio.
- **Sin llamadas síncronas en el camino de compra.** Eventos y copias locales (como ADR-10).
- **Reglas que no dependan del orden de llegada de los mensajes.** Los servicios coinciden mediante
  datos que ambos conocen (identificadores, fechas límite).

## D1. queue-service publica `admission.granted` y `admission.ended`

queue-service es dueño del pase; reservation-service guarda una copia de solo lectura (tabla
`admissions`) alimentada por esos eventos. Corrige la tabla 2.2 del SAD.

## D2. Outbox sobre Redis Stream en queue-service

El cambio de estado y el mensaje se escriben en el mismo script Lua (atómico):

```
Lua:    HSET entry estado=ADMITTED pass=...   +   XADD q:outbox {admission.granted ...}
Relay:  XREADGROUP → publica con publisher confirm → XACK + XDEL
```

Con AOF, si se pierde el último segundo se pierden juntos estado y mensaje. Los consumidores
descartan duplicados por `event_id` y el alta del pase es idempotente por `pass_id`.
Descartado: PostgreSQL en queue-service (contra ADR-03) y publicar tras escribir (doble escritura).

## D3. El tope cuenta pases activos

`retenciones activas ≤ pases activos ≤ tope`, porque cada pase permite como máximo una retención
activa (I3). queue-service no necesita datos de reservation. El hueco se libera al terminar el pase
(PAID, ATTEMPTS_EXHAUSTED, LEFT, INACTIVE, EVENT_CANCELLED).
Costo: un admitido inactivo ocupa su hueco hasta 10 min (configurable).
Cambia la redacción de R8 y la alinea con 4.4.

## D4. Fin del pase y temporizador de inactividad

**a) Tercer intento.** reservation es dueño del contador: tabla `attempts` con clave
`(event_id, user_id, pass_id)`. Al llegar a 3 rechaza nuevas retenciones con ese pase en la misma
transacción y publica `hold.closed` con `attempts=3`. queue-service termina el pase (DONE) y publica
`admission.ended (ATTEMPTS_EXHAUSTED)`. Un pase nuevo empieza en cero sin mensajes de reinicio.

**b) Primera retención.** Evento nuevo `hold.created` (reservation → queue). Fecha límite común
`inactive_expires_at` (ya viaja en `admission.granted`):
- reservation rechaza retenciones posteriores (`403 admission_expired`);
- queue-service vence el pase en `inactive_expires_at + margen` (30 s) solo si no recibió `hold.created`.

Si el broker cae más que el margen, reservation respeta la retención existente; solo el contador de
huecos queda desajustado en uno hasta que la retención termina (D6).

## D5. Una entrada activa por usuario y evento

R8: como máximo una entrada WAITING o ADMITTED. Desde DONE, LEFT o EXPIRED, `POST /entries` crea una
nueva entrada (nuevo `entry_id` y `pass_id`) al final de la fila.

## D6. `pass_id` en `hold.created` y `hold.closed`

Ambos mensajes llevan el `pass_id` con el que se hizo la retención. queue-service **solo los aplica si ese
`pass_id` es el del pase vigente de la entrada** (entrada `ADMITTED` y mismo `pass_id`). Si no lo es
(entrada en espera, terminada, inexistente o con un pase posterior): ack, registro en
`processed_messages` y nada más; no cambia la entrada ni el contador de pases, y no se publica nada.

Sin este dato, un `hold.closed` atrasado del pase anterior podría terminar el pase nuevo de quien
reingresó a la fila (D5): p. ej. el usuario sale con una retención activa, vuelve a entrar, es
admitido, y después expira la retención antigua. Un `hold.created` atrasado detendría el temporizador de
inactividad del pase nuevo, que ocuparía su hueco sin límite. El SAD 3.4 no incluía `pass_id` en
`hold.closed`.

Consecuencia en D4b: un `hold.created` que llega después de vencer el pase no lo revive. La retención
que reservation ya aceptó sigue su curso y no cuenta para el tope hasta que termina.

## Ajustes menores

- **Paso directo:** si no hay nadie esperando y hay tasa y huecos, el script de entrada admite en el
  acto con el mismo token bucket del worker; siempre se emite pase.
- **Barrido de expiración:** cada ≤ 5 s (M8).

## Cambios de contrato

| Cambio | Tipo |
|---|---|
| queue-service publica `admission.granted` y `admission.ended` | Corrección SAD 2.2 |
| Evento `hold.created` (reservation → queue) | Aditivo, SAD 3.4 |
| `pass_id` en `hold.created` y `hold.closed` (D6) | Aditivo, SAD 3.4 |
| `ended_reason` en `QueueEntry` (IMP-8) | Aditivo, SAD 3.2 |
| Error `403 admission_expired` en `POST /v1/holds` | Aditivo, SAD 3.2 |
| Error `403 attempts_exhausted` en `POST /v1/holds` (IMP-6) | Aditivo, SAD 3.2 |
| `attempts` indexado por `pass_id` | Interno de reservation |
| `GET /psp/charges/{reference}` (IMP-21) | Aditivo, SAD 3.2 |
| Timeout reservation → payment: 1,2 s (IMP-25) | Desviación, SAD 4.4 |
| `reason=platform_failure` en `402 payment_declined` (IMP-19) | Aditivo, SAD 3.2 |
| R8: tope sobre pases activos; una entrada activa por usuario | Regla |
| Entrada nueva permitida desde un estado final | Máquina de estados, SAD 2.3 |
| `GET /v1/seat-map/{eventId}`: asientos no libres (IMP-46) | Aditivo, SAD 3.2 |
| `friends_admitted`, `holder_ticket` y `has_purchased` en `QueueEntry` (IMP-48) | Aditivo, SAD 3.2 |
| queue-service consume `friendship.*` y `ticket.issued` (IMP-48) | Topología del broker |
| `GET /v1/beneficiaries/{eventId}` (IMP-49) | Aditivo, SAD 3.2 |
| Integration (2026-12-28): catalog-service routes in the OpenAPI (`/v1/cities`, `/v1/venues`, `/v1/venues/{id}/plan`, `/v1/events/...`, `/v1/manager/events`) | Additive, SAD 3.2 |
| Integration: profile-service routes in the OpenAPI (`/v1/profile/me`, `/v1/friends/...`) | Additive, SAD 3.2 |
| Integration: error codes `invalid_cursor`, `venue_not_found`, `zone_not_found`, `seat_not_found`, `price_missing`, `venue_date_taken`, `event_published`, `profile_not_found`, `friend_limit_reached` | Additive, SAD 3.2 |
| Integration: queues `catalog-service.events` (`availability.*`) and `profile-service.events` (`user.registered`), with retries and DLQ | Broker topology |
| Integration: catalog-service is the real producer of `event.published` and `event.status_changed` (the message contracts do not change; the group version sent other fields and was adapted) | Producer change |
| Integration: profile-service accepts the same email rule as auth-service (it rejected reserved domains such as `.test`) | Validation |
| `genre` on catalog events (create, update, list filter `?genre=`), for the catalogue page; not added to `event.published` (2026-12-28) | Additive, SAD 3.2 |
| M1 (2026-12-28): catalog manager API follows SAD 3.2 actions: `PATCH …/prices`, `POST …/pause`, `…/resume`, `…/cancel` (202). The integration's `PATCH /v1/manager/events/{id}` keeps only descriptive fields (genre, sale opening, cancellation window) | Correction to SAD 3.2 |
| M1: `POST /v1/manager/events/{id}/publish` (DRAFT → ON_SALE). SAD 3.2 has DRAFT but no route to leave it | Additive, SAD gap |
| M1: CLOSED is set by catalog when the event starts, never requested (SAD 1.x: "a manager cannot close a sale"; the integration allowed it) | Correction |
| M1: message `event.prices_changed` (catalog → reservation): every zone's price after a change while PAUSED (R14). SAD 3.4 lets prices change but says no message carries them | Additive, SAD gap |
| M1: `ticket.cancelled` data = SAD 3.4 fields (`ticket_id`, `order_id`, `reason`, `refund_amount_minor`) plus `event_id`, `holder_id`, `payer_id`, `seat_id`, `currency`, `cancelled_at`; reasons `HOLDER_CANCELLED`, `EVENT_CANCELLED` | SAD 3.4, completed |
| M1: `POST /v1/tickets/{id}/cancel` (holder only; payer → 403 `not_ticket_holder`, anyone else → 404; 409 `cancellation_window_closed`); no Idempotency-Key, repeating it answers the cancelled ticket | SAD 3.2 |
| M1: `GET /v1/manager/events/{id}/sales` in reservation (free/held/sold and revenue per zone), routed by `X-Event-ID` | SAD 3.2 |
| M1: error codes `prices_locked` (replaces `event_published`), `pause_window_closed`, `cancellation_window_closed`, `not_ticket_holder`; `Ticket` gains `cancelled_at`, `cancellation_reason`, `refund` | Additive |
| M3: `event.published` gains optional `cancellation_window_hours` (default 48) so reservation applies R12 without reading catalog; catalog lets it change only while DRAFT. A cancelled ticket frees its seat and its holder's claim; the reservation stays CONFIRMED and the order PAID (the sale happened); the refund is the seat's price | Additive |
| M4: the sold tickets of a cancelled event are cancelled by the sweeper (batches, every ≤ 5 s), not in the message handler: a payment confirmed at the same moment is caught by the next pass | Internal to reservation |
| M5: reservation consumes `event.prices_changed`. `reservation_seats.price_minor` keeps the price each seat was held at: it is what is charged and refunded, whatever the current price. A message ahead of its `event.published` is retried | Broker topology, additive migration 0005 |
| M5: `GET /v1/events/{id}/plan` is cached 5 s instead of 300 s, because it carries prices | Correction |
| M6: `GET /v1/events` filters `venue_class`, `from` and `to` (dates on `event_date`, both included) | SAD UC01 |
| M6: in `/sales`, revenue is what was paid for the tickets still `ISSUED`; 422 `event_mismatch` if `X-Event-ID` differs | SAD 3.2, completed |
| M13: `event_date` must be the day of `starts_at` at the venue (UTC-6 in the three cities), otherwise 422: R13 is enforced on it | Correction, R13 |
| M13: `GET /v1/manager/events` is paginated (`limit`, `cursor`, `next_cursor`), 20 per page | Correction to SAD 3.2 |
| M12: reservation repeats `availability.snapshot` for open events with a zone not announced for 10 s, and catalog answers `stale: true` when `as_of` (of the oldest zone) is over 30 s old. Without the repetition a quiet event would look like a failure | SAD S4, completed; additive migration 0006 |
| M12: `availability.*` gain optional `unavailable` (seats held or sold); `GET /v1/events/{id}/zones/{z}/seatmap` returns it with `as_of` and `stale`, public and without calling reservation | Additive, SAD UC02 |
| M12: sent availability messages are deleted from the outbox after 1 h, and their ids from catalog's `processed_messages` after 1 day (the version already discards repeats) | Internal |
| M14: per-IP limit in the edge Traefik on `/v1`: 100/s, burst 200 (`EDGE_RATE_PER_SEC`, `EDGE_RATE_BURST`; 0 disables it, as the load tests do). On Docker Desktop every client of the host shares one address, so it acts as a total there. The 429 is a `problem+json`, except on `/v1/auth`, where auth-service's own 429 must pass unchanged and the edge's is plain text. Replaces the "no per-IP limit" of IMP-39 | SAD 2.2, 4.4 |
| M15: `deploy/backup.sh` (`pg_dump` of the five databases) and `deploy/restore.sh`. Redis and RabbitMQ are not backed up: on restore the queue is emptied and rebuilt by sending again `event.published`, `event.status_changed`, `friendship.*` and `ticket.issued` from the outboxes, so rows of those types must never be purged. Tested on 2026-12-29 on an empty copy of the platform (72 s, then a purchase) and over a running one (50 s) | SAD 4.3, completed |
| M16: `reservation-worker`, same image with `ROLE=worker`, runs the consumer, the outbox relay and the background loops; the two `reservation-service` instances (`ROLE=api`) only answer HTTP. One replica: without it nobody new can hold (admissions wait) but the API stays up. The API pool has no previous ping | SAD 2.4, changed; measured in `resultados-fase-5.md` §5.1 |
| M11 (Mario, 2026-12-29): every service verifies the RS256 signature, the issuer and the expiry of the user token with auth-service's public keys (`JWKS_URL`). They are cached in memory, read again every 5 min and when a token brings an unknown key, at most once every 5 s. This is a second synchronous call between services, but outside the request path: with auth-service down, sales go on with the keys already read; only a service that has just started without them answers 503. auth-service joins the `link` network. Load tests and stubs sign with the real key, read from auth-db by `scripts/signing-key.sh` with access to Docker: the services have no test mode | SAD 4.5 and 2.4, changed |
| M9 (Mario, 2026-12-29): an instance that is leaving answers 503 in `/health/ready` while `/tmp/draining` exists, so the gateway drops it before it stops. A service accepts a schema newer than its own and never downgrades it: migrations only add. `CATALOG_VERSION` / `RESERVATION_VERSION` choose the image; default 1.1.0 | SAD 4.7, completed |
| M9: `CatalogEvent.city_name`, optional: the name of the city, stored with the event; the migration fills it in for the existing ones, and the city of the venue is used if it is empty | SAD 4.7; contract, additive |

## Decisiones de implementación

Tomadas en la Fase 0. No cambian reglas de negocio.

- **IMP-2. `seats_unavailable`.** El SAD usa también `insufficient_inventory` (S3, paso 2) para el mismo
  caso. El único código es `409 seats_unavailable` (SAD 3.2).
- **IMP-3. Base de reservation en red privada.** La tabla del SAD 2.4 la coloca en `event`; TB3 exige una
  red por servicio y su almacén. Se usa `reservation_data`: ni event-gateway alcanza la base.
- **IMP-4. Token de servicio firmado.** HS256 con secreto compartido (`SERVICE_TOKEN_SECRET`), `aud` y
  `scope`. El token de usuario sigue sin verificar la firma en la demostración (SAD 4.5).
- **IMP-5. Proxy del socket de Docker.** Traefik descubre contenedores a través de un proxy de solo
  lectura, uno por stack, en lugar de montar `docker.sock`. Añade 64 MB de límite por stack.
- **IMP-6. Códigos de error no definidos en el SAD.** `bad_request`, `missing_header`, `unauthorized`,
  `forbidden`, `account_not_verified`, `insufficient_scope`, `not_found`, `method_not_allowed`,
  `validation_error`, `http_error` e `internal_error`, además de `admission_expired` (D4b). Un pase con 3 intentos responde
  `403 attempts_exhausted`, que prevalece sobre `invalid_admission_pass` aunque ya haya llegado
  `admission.ended`. El catálogo completo es `ErrorCode` en el OpenAPI; una prueba impide usar códigos
  que no estén en él.

La numeración corresponde a los puntos 2 a 6 de la revisión de la Fase 0 (el punto 1 es D6).

Tomadas en la Fase 1 (diseño completo en `docs/diseno-fase-1-queue.md`):

- **IMP-7. Qué cuenta para `3 × capacidad`.** Las entradas activas: WAITING + ADMITTED.
- **IMP-8. `ended_reason` en `QueueEntry`.** Campo aditivo con el motivo del estado final, para que el
  cliente pueda decir "evento cancelado" (S6, paso 2). Con `CANCELLED`: WAITING→LEFT y ADMITTED→DONE.
  Con `CLOSED`: WAITING→LEFT (`EVENT_CLOSED`) y los pases terminan por su cuenta.
- **IMP-9. Tasa estricta.** Un token bucket solo permite `tasa + ráfaga` en un segundo, lo que viola M15.
  Se añade una ventana deslizante de 1 s, común al worker y al paso directo.
- **IMP-10. `hold.closed` también detiene la inactividad.** Prueba que hubo retención aunque llegue
  antes que su `hold.created`.
- **IMP-11. Arranque del worker.** No vence pases durante el margen (30 s) tras tomar el lock, para
  consumir antes los `hold.created` atrasados.
- **IMP-12. Apertura de la admisión.** Hacen falta las dos cosas: `ON_SALE` recibido y `sale_opens_at`
  alcanzada. En `PAUSED` se puede hacer fila, pero no se admite; la inactividad sigue corriendo, porque
  la fecha límite es común con reservation (D4b).
- **IMP-13. Estáticos con nginx.** El SAD asigna a Traefik los archivos estáticos (sección 2.2 y tabla 2.4),
  pero Traefik v3 es solo un proxy y no puede servirlos. Los sirve `web-client` (nginx) detrás de Traefik.

Tomadas en la Fase 2 (diseño completo en `docs/diseno-fase-2-reservation.md`):

- **IMP-14. Pase desconocido.** reservation no distingue un pase inventado de uno cuyo
  `admission.granted` no ha llegado: con formato válido responde `admission_not_ready` (reintentar en 1 s) y
  con formato inválido, `invalid_admission_pass`. El cliente debe limitar los reintentos.
- **IMP-15. Qué respuestas se repiten.** La clave de idempotencia (por usuario) solo guarda los 200 y 201.
  Un error deshace la transacción, clave incluida: no tuvo efecto y se vuelve a evaluar.
- **IMP-16. Disponibilidad.** La retención no escribe `availability.changed` en el outbox: anota la zona en
  `availability_changes` en su transacción, y un publicador (cada 1 s) pasa las zonas anotadas al outbox
  con la versión siguiente. Conserva la atomicidad y no serializa las retenciones de una zona.
- **IMP-17. Asientos y beneficiarios inválidos.** 0 o más de 6 asientos, repetidos o inexistentes responden
  `seats_not_contiguous` en el paso 5. Dos asientos para la misma persona: `invalid_beneficiary` con
  `reason=duplicate_beneficiary`.
- **IMP-18. CANCELLED.** El barrido cancela las retenciones ACTIVE del evento (`EVENT_CANCELLED`, sin intento).

Tomadas en la Fase 3 (diseño completo en `docs/diseno-fase-3-pago.md`):

- **IMP-19. Fallo de plataforma no cuenta.** S2 6b cuenta un intento si el pago "no existe"; R10 dice que las fallas de
  la plataforma no cuentan. Prevalece R10: cobro inexistente, `psp_timeout` y plazo agotado cierran con
  `PLATFORM_FAILURE` sin intento. Si la respuesta es síncrona: `402 payment_declined` con `reason=platform_failure`.
- **IMP-20. Reembolso de todo éxito sin venta.** El SAD lo pide para EXPIRED_UNPAID; también se aplica a
  PAYMENT_FAILED (un cobro dado por inexistente que aparece después).
- **IMP-21. `GET /psp/charges/{reference}`.** Aditivo. Sin él, un cobro sin respuesta no podría resolverse nunca.
- **IMP-22. Plazo de pago.** Al pasar a PAYING `expires_at` es ahora + 120 s, menos 2 s de margen para que el cierre
  quede dentro de M12. Nunca excede en más de 120 s la fecha original.
- **IMP-23. Qué respuestas de checkout se repiten.** 200, 202 y los errores con efecto (402, 409 tras el cobro),
  además de IMP-15. Si la petición original no dejó respuesta, se responde con el estado actual de la orden.
  Otra clave sobre la misma retención no cobra otra vez: devuelve el estado de su orden.
- **IMP-24. Evento cancelado mientras se paga.** PAYING→CANCELLED y orden EXPIRED_UNPAID; un éxito posterior se reembolsa.
- **IMP-25. Desviación del SAD 4.4: 1,2 s por intento.** reservation → payment usa 1,2 s en lugar de 1,4 s. Con payment
  sin responder, el SAD suma 4,8 s (3 × 1,4 + 0,2 + 0,4) y el 202 medido llegó a 4,9 s, casi en el límite de 5 s del
  cliente. Ahora el peor caso es 4,2 s. Sigue por encima del 1,0 s de payment → psp-sim, que alcanza a responder PENDING.

Tomadas en la Fase 4 (pantallas en `docs/diseno-fase-4-cliente.md`):

- **IMP-26. Límite por cuenta.** Por cabecera `Authorization` (SAD 4.5). Total previsto: 10/s con ráfaga de 20 en las
  rutas `/v1` y 1/s con ráfaga de 10 en `POST /v1/holds`. El contador es de cada instancia del api-gateway y Traefik
  alterna entre ellas, así que cada una se configura a la mitad (5/s y 10; 1 cada 2 s y 5). Si cambia el número de
  réplicas hay que ajustarlo; con una sola instancia sana, el límite efectivo es la mitad.
  Cualquier ruta `/v1` puede responder `429 too_many_requests`.
- **IMP-27. `problem`.** Traefik no genera cuerpos propios: un nginx sin lógica por stack da los problem+json de 503 y
  429. Solo se sustituye lo que produce un gateway (429, 502, 504 y falta de backend sano); los 503 de los
  servicios (`payment_unavailable`, `queue_full`...) pasan intactos. Añade 64 MB de límite por stack.
- **IMP-28. Mapa de asientos estático.** El plano, los amigos y los tokens salen de `demo.json` (simula catalog, profile
  y auth). Desde la Fase 6 los tokens los emite auth-service (IMP-44). El estado de cada asiento lo da desde el
  2026-12-09 `GET /v1/seat-map/{eventId}` (IMP-46); lo definitivo sigue siendo la respuesta de la retención.
- **IMP-29. Observabilidad.** Prometheus y Grafana (solo en 127.0.0.1, lectura anónima).

Tomadas en la Fase 5:

- **IMP-30. Loki y Promtail.** Promtail lee los logs de los dos stacks por un proxy de solo lectura propio (IMP-5), no por
  `docker.sock`. Etiquetas: stack, servicio, contenedor y nivel; `request_id` se busca en el texto (cardinalidad). 7 días.
  Verificación: `bash scripts/verify_logs.sh`. psp-sim simula un sistema externo y no recibe el `X-Request-ID`.
  Añade 64 MB (proxy) a los 640 MB previstos en el SAD.
- **IMP-31. Log de acceso.** api-gateway y event-gateway lo escriben en JSON: hora, método, ruta, router, estado, duración
  y `X-Request-ID`; sin `Authorization` ni IP. El traefik del borde no. Desviación del SAD 4.6: Traefik no genera el
  identificador que falta; lo genera el servicio y el gateway lo registra desde la respuesta (`downstream_`). El cliente web
  siempre lo envía. Añade una línea por sondeo: con 1 000 sondeos/s, promtail lee unas 1 000 líneas/s más.
- **IMP-32. Desviación de la tabla 2.4 del SAD: dos instancias de queue-service** (256 MB cada una, en lugar de una). Con un
  proceso se satura un núcleo a unos 390 sondeos/s; con dos réplicas, a unos 700 (sondeo p95 92 y 133 ms en dos corridas; unirse p95 219 ms en la segunda, sobre los 200 ms de M14). El lock de admisión, el outbox y
  el consumidor ya admitían varias instancias. Réplicas y no procesos de Uvicorn: Prometheus lee cada una por DNS. El
  api-gateway las descubre por el proxy del socket, igual que event-gateway (IMP-5), y responde 503 si no queda ninguna.
- **IMP-33. Gateways a 512 MB** (traefik, api-gateway y event-gateway; el SAD prevé 128 MB). Ajuste tras smoke test (SAD
  1.5): con 128 MB el kernel mata a Traefik a unos 340 sondeos/s. Comprobado el
  2026-12-03: a 698 sondeos/s Traefik llega a 316 MB sin reinicios. Con la carga completa (E2, 10 000 en espera) no basta:
  el kernel lo mató 2 veces por memoria y los api-gateway llegaron al límite. Con 1 GB (corridas `mem-full` y `r2-full`)
  también se llenó; sin 5xx de la fila (`w4-full`) llegó a 698 MB.
- **IMP-34. Meta de M2 en la demo: 600 ms.** p95 de `POST /v1/holds` ≤ 600 ms con hasta 50 retenciones admitidas/s,
  409 incluidos (la columna de la demo del SAD 1.6; los 800 ms son del contexto real). Se mide solo en E2
  (`tests/load/analyze.py`); la ráfaga de 200 simultáneas de E1 es un dato complementario. Resultados en
  `docs/resultados-fase-5.md`.

Tomadas en la Fase 6 (auth-service, diseño en `docs/diseno-fase-6-auth.md`):

- **IMP-35. Clave de firma en auth_db.** RS256 con una clave RSA de 2048 bits que auth-service genera la primera vez
  (bloqueo consultivo para que dos arranques no creen dos) y guarda en `signing_keys`; el `kid` va en la cabecera y la
  clave pública en `/.well-known/jwks.json`. No hay rotación de claves: el JWKS publica la única clave; rotarla queda fuera del alcance de la demo.
- **IMP-36. Claims y respuesta del login.** `iss=ticketguard-auth`, `sub` = `user_id`, `role`, `verified`, `iat`, `exp`
  (15 min) y `jti`. El login, el registro con sesión y el refresh devuelven además `user` (id, correo, rol, verificado)
  para que el cliente no decodifique el token. queue y reservation siguen leyendo el token sin verificar la firma (SAD 4.5).
- **IMP-37. Refresh token opaco con rotación.** 256 bits aleatorios; en la base solo su SHA-256. Cada uso lo marca usado y
  emite otro de la misma familia con 7 días de vida (la sesión vence tras 7 días sin uso). Reusar uno ya usado revoca la
  familia completa (robo probable). `POST /v1/auth/logout` (aditivo al SAD) revoca la familia y responde 204 siempre.
- **IMP-38. Argon2id con los mínimos de OWASP.** m = 19 MiB, t = 2, p = 1; hash en un hilo y como mucho 8 a la vez por
  instancia (unos 150 MB en el peor caso, dentro de 384 MB). Un correo desconocido también calcula un hash para no
  revelar por tiempo qué cuentas existen. Los hashes con parámetros viejos se recalculan al iniciar sesión.
  Con el umbral dinámico de mmap de glibc los búferes de 19 MiB quedaban retenidos y el proceso llegaba al límite de
  384 MB a 20 logins/s (lo mataba el kernel); la imagen fija `MALLOC_MMAP_THRESHOLD_=1048576` y `MALLOC_ARENA_MAX=2`
  y el pico baja a unos 200 MB.
- **IMP-39. Límites de auth en memoria y por correo.** Login: 5 fallos en 15 min y 30 intentos por minuto por correo;
  recuperación: 3 por hora. Responde 429 `too_many_requests` con `Retry-After`. Con una sola instancia el contador en
  memoria basta; con varias habría que llevarlo a Redis. No hay límite por IP: detrás de Traefik todos los clientes de la
  demo comparten dirección, y el api-gateway no aplica a `/v1/auth` su límite por `Authorization`.
- **IMP-40. Alta interna para el seeder.** `POST /internal/v1/accounts` (token de servicio HS256, `aud=auth-service`,
  `scope=accounts:seed`) crea cuentas con rol `manager` o sin verificar; el registro público siempre crea `user`
  verificado (SAD 1.2: la verificación del correo se da por hecha). La ruta no se publica en el gateway.
- **IMP-41. Cambiar o recuperar la contraseña cierra todas las sesiones.** Revoca todos los refresh tokens y los enlaces de
  recuperación pendientes. El access token vigente sigue valiendo hasta 15 min (no hay lista de revocación). El cliente
  que hizo el cambio vuelve a iniciar sesión sin pedir nada.
- **IMP-42. Correos en el log.** Verificación y recuperación se escriben en el logger `ticketguard.mail` de auth-service; el
  enlace de recuperación vale 30 min y un solo uso. La respuesta a `password-reset` es 202 exista o no la cuenta.
- **IMP-43. `user.registered` sin consumidor.** Se publica por outbox (SQL, como payment) para profile, que está fuera de
  alcance; el broker lo enruta y nadie lo lee en este repositorio.
- **IMP-44. Cliente con sesión real.** `demo.json` (seeder) ya no lleva tokens: solo eventos (simula catalog) y nombre y
  amigos de cada cuenta (simula profile). La sesión vive en `sessionStorage` (una por pestaña, para probar varias cuentas
  a la vez); el access token se renueva 60 s antes de vencer, y un 401 inesperado provoca un refresh y un único reintento.
  Si el refresh falla, vuelve a `login.html?next=...` (solo rutas del mismo sitio). El generador de tokens HS256 de
  `scripts/` queda solo para las pruebas de carga.
- **IMP-45. Apertura de la fila por evento.** `event.published` admite un campo opcional `queue_opens_at` (no posterior a
  `sale_opens_at`). queue-service guarda la diferencia como antelación del evento; sin el campo usa
  `QUEUE_OPENS_BEFORE_SALE_MIN`. Si la fila abriría después de la venta, el mensaje va a la DLQ. Es un campo opcional, así
  que el contrato sigue en v1. Para crear eventos de prueba: `bash scripts/nuevo-evento.sh <seg_fila> <seg_venta>`.

Tomadas tras la Fase 6 (salas con forma y mapa con ocupados, 2026-12-09):

- **IMP-46. Mapa de asientos con ocupados.** Elegir asientos sin saber cuáles están tomados producía muchos
  `409 seats_unavailable`. reservation-service expone `GET /v1/seat-map/{eventId}` (con `X-Event-ID`, como el resto de
  sus rutas): la lista de `seat_id` retenidos o vendidos y `as_of`. Es informativa; la asignación sigue siendo el
  `UPDATE ... WHERE status='FREE'` de la retención. Cada instancia guarda la respuesta por evento
  `SEAT_MAP_CACHE_SEC` (1 s) para que el sondeo no llegue a la base; el cliente la consulta al abrir el mapa y cada 5 s
  (límite por cuenta del gateway: 5/s), y si un asiento elegido aparece ocupado suelta la selección y avisa. No se usa
  `/v1/events/...` para no chocar con las rutas que catalog pueda tener al integrar. Cambio aditivo: los demás
  equipos no tienen que hacer nada.
- **IMP-47. Salas con forma y ocupación inicial (solo demo).** El stub de catalog genera tres salas: teatro cuadrado
  (900 asientos), auditorio en abanico (unos 2 mil) y estadio elíptico (unos 5 mil). Las coordenadas `x, y` de cada
  asiento y el plano (`plan`: escenario, campo y punto al que miran) solo van en `demo.json`, el catálogo que lee el
  cliente; `event.published` no cambia. En los tres eventos de la demo el 20 % de los asientos ya está ocupado: no se
  ponen a la venta (no van en `event.published`) y `demo.json` los lista en `off_sale`. Los eventos de prueba
  (`seeder event`, `nuevo-evento.sh`) salen completos, porque las pruebas e2e eligen asientos fijos.
- **IMP-48. Avisos de amigos en la fila.** Quien espera en la fila se entera de que un amigo ya está eligiendo
  asientos (puede comprarle su boleto: sigue en la fila) y de que un amigo le compró un boleto (puede salir o quedarse
  para comprar a sus otros amigos). Para no cargar la base de reservation con el sondeo de la fila (el SAD reserva
  ese sondeo a queue-service), queue-service consume `friendship.created`, `friendship.removed` y `ticket.issued`
  (sin cambiar sus esquemas) y guarda en Redis los amigos de cada usuario con la fecha de la amistad, el ticket de
  cada titular y quién ya compró.
  `GET /v1/queues/{eventId}/entries/{entryId}` añade, solo si aplican: `friends_admitted` (amigos con pase vigente cuya
  amistad cuenta, R4), `holder_ticket` y `has_purchased` (I3: ya no podrá retener). Un alta o baja de amistad más
  vieja que la última aplicada a la pareja se ignora. El aviso del ticket llega al emitirse, es decir, tras el pago;
  mientras la retención del amigo sigue activa, la fila no lo sabe (el mapa sí, IMP-49).
- **IMP-49. Beneficiarios en el mapa.** reservation-service expone `GET /v1/beneficiaries/{eventId}`: el usuario y sus
  amigos con `available` y el motivo si no (`has_seat`: ya tiene asiento retenido o vendido, I2;
  `friendship_too_recent`, R4), más `can_buy` (false tras confirmar su compra, I3). La lista del mapa muestra a todos y
  deshabilita a quien no se le puede comprar, sin obligar a incluir al propio usuario; así se evita el
  `409 beneficiary_already_has_ticket`. Solo la consultan los admitidos (dentro del tope de pases), cada 5 s.
  Se mantiene I3: una compra por cuenta y evento. Quien recibió su boleto de un amigo no compró, así que puede hacer
  su propia compra para otros; quien ya compró puede volver a formarse (D5), pero no retener otra vez.

## Limitaciones conocidas

- **LIM-1. `hold.created` tardío.** Si el broker está caído más que el margen de D4b (30 s), queue-service
  vence un pase cuya retención ya fue aceptada y concede el hueco a otra persona. Mientras esa retención
  siga activa (10 min, o 12 con pago) puede haber más retenciones activas que el tope. No hay sobreventa:
  el tope protege la carga, no el inventario. `late_hold_created_total` (queue-service) cuenta los casos.
  El mismo exceso ocurre si alguien sale de la fila con una retención activa (D6); ese caso no se cuenta.
- **LIM-2. psp-sim en memoria.** Si se reinicia, olvida los cobros: uno PENDING se da por no hecho (`psp_timeout`).
- **LIM-3. Breaker con tráfico bajo.** Con payment detenido, cada checkout tarda hasta 4,2 s; en serie no hay 5 fallos
  en 10 s y el breaker no abre. Es consecuencia de contar por checkout (SAD S2) y solo se nota sin concurrencia.
- **LIM-4. Detección de la caída.** Tras una caída brusca de reservation, hasta que Docker o el health check la detecta
  una petición puede tardar 1 s en recibir el 503; si el proceso se cuelga sin morir, espera hasta que el health check lo
  retira (unos 7 s; el cliente corta a los 5 s). Después, la respuesta es inmediata.
- **LIM-5. Eventos abiertos en la fila.** El worker de admisión recorre 10 veces por segundo todos los eventos de
  `q:events`: 48 eventos de prueba sin cerrar costaban un 25 % de un núcleo. Los eventos se cierran al pasar a CLOSED.
- **LIM-6. Capacidad de redis-queue.** Unos 392 B por entrada (24 h) y 120 B por mensaje procesado (7 días); con 192 MB y
  `noeviction`, al llenarse unirse a la fila responde 503. Las corridas de carga usan un volumen de Redis propio.
- **LIM-7. 404 tras reiniciar el borde.** Una conexión keep-alive abierta mientras Traefik arranca, antes de cargar sus rutas,
  recibe `404 page not found` hasta que se cierra. Reproducido sin carga el 2026-12-03: 34 de 60 conexiones seguían en 404
  y una conexión nueva funcionaba. En la E2 completa fueron 42 127 sondeos en 404 (ventana de análisis).
