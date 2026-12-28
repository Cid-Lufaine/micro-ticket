# Resultados de la Fase 5 — Validación y experimentos

Informe de la sección de venta de un ticket y fila virtual frente a los objetivos M2, M3, M5, M6, M8, M12 y M14–M17
del SAD 1.6, con los experimentos E1, E2 (fases de fila y retenciones), E3 (a, b, d) y E6 del SAD 6.
Los umbrales son los del SAD (M2 con el valor de la demo, ver abajo); ninguno se ajustó después de medir.

## 1. Entorno

| | |
|---|---|
| Equipo | Un portátil: Intel Core i7-11800H, 8 núcleos físicos, 16 CPU lógicas; 64 GB de RAM, 31 GiB asignados a Docker |
| Software | Windows 11, Docker Desktop (WSL 2, kernel 6.18), Docker Engine 29.8.2, Compose v5.5.1 |
| Imágenes | Servicios propios 0.1.0 (construidos el 2026-12-02); postgres 16, redis 7, rabbitmq 3.13, traefik v3.7, nginx 1.28 (digests fijos en los compose) |
| Generador | Locust en el mismo equipo (contenedor `load`, cuota de 4 CPU y 2 GB), no en una segunda máquina como pide el SAD 6 |
| Configuración definitiva | 2 réplicas de queue-service (IMP-32), gateways a 512 MB (IMP-33), 2 de reservation-service salvo en las variantes ×1, admisión a 50/s con tope de 1 000 pases activos, retención de 600 s (30 s en E6) |
| Datos | Seed de 5 000 cuentas; evento clase B (5 000 asientos) o C (1 000), nuevo en cada corrida; redis-queue con un volumen propio y vaciado antes de cada corrida (LIM-6) |
| Corriente | Equipo conectado a la corriente en todas las corridas válidas |

Las mediciones son en el punto de entrada (Traefik), sin la latencia de Internet. Con el generador en la misma máquina,
sus CPU compiten con los servicios: en E2 la VM llega a usar unas 10 de las 16 CPU lógicas.

Corridas válidas: las de `tests/load/results/` desde `20261203-103117` (las de `descartadas/` y `diag/` no cuentan).
Tres rondas completas de E2, E3 b, E3 d y E6 y diez repeticiones de E1. Tabla completa: `bash tests/load/run.sh` deja
`summary.json` en cada carpeta y `python tests/load/aggregate.py` (dentro de la imagen `load`) da mediana [mín.–máx.].
Los resultados no se versionan (`tests/load/results/` está en `.gitignore`); la tabla agregada está en
`docs/resultados-fase-5-datos.txt`.

## 2. Resumen

| Objetivo | Meta de la demo | Resultado (mediana [mín.–máx.]) | ¿Se cumple? |
|---|---|---|---|
| **M2** p95 de `POST /v1/holds`, 409 incluidos | ≤ 600 ms con hasta 50 retenciones admitidas/s | 398 ms [200–1 183] al nivel más bajo (72 peticiones/s, 44 creadas/s); 2,2–3,8 s en los demás | **No** |
| **M3** p95 de checkout con pago simulado | ≤ 3 s a 25 pagos/s | 1,1 s [0,7–2,2] a 21 pagos/s; 3,1–4,4 s a 14–18 pagos/s con más carga | **No a 25/s** (sí a 21/s) |
| **M5** sobreventa | 0 | 0 violaciones de invariantes en todas las corridas | **Sí** |
| **M6** efecto duplicado con la misma clave | 0 | 0 (E1 c: 40 cuentas × 5 intentos simultáneos, ×10; E1 d: pagos dobles; E3 b: 1 800 repeticiones) | **Sí** |
| **M8** asientos libres tras vencer | ≤ 15 s | máx. 5,1 s (300 de 300) | **Sí** |
| **M12** pago incierto resuelto | ≤ 120 s, nunca éxito antes de PAID | EXPIRED_UNPAID a los 117,1 s; éxito tardío reembolsado; nunca PAID sin pago | **Sí** |
| **M14** p95 de unirse y consultar | ≤ 200 ms a ~1 000 sondeos/s | ≤ 144 ms hasta ~550 sondeos/s; a ~700/s, 1 de 3 corridas por encima; a ~1 250 ofrecidos, 6–8 s | **No a 1 000/s** |
| **M15** control de admisión | 0 violaciones; "fila llena" ≤ 200 ms | 0 violaciones; fila llena p95 13–22 ms | **Sí** |
| **M16** 5xx en retener y checkout | < 1 % | 0 % [0–4,4] al nivel más bajo; 14–26 % con más carga; 3,0 % [1,0–7,9] en E1 e | **No** |
| **M17** agotamiento | vendidos = capacidad, nada HELD tras vencer | 100 % solo en 1 de 10 repeticiones; mediana 974 de 1 000 [944–1 000]; 0 HELD al final en las 10 | **No** |

Máximo sostenido medido (3 de 3 corridas dentro de la meta): la fila sola cumple M14 hasta unos 550 sondeos/s;
la compra no cumple M2 en las tres corridas en ningún nivel. El mejor punto es 290 sondeos/s con 50 admisiones/s
(reservation ×2 con tope): M2 en 2 de 3, M3 en 3 de 3 a 21 pagos/s, M16 en 2 de 3.

## 3. Resultados por experimento

### 3.1 E2 — pico de apertura (fila y retenciones)

Clase B. `USERS` = n: n × 10 cuentas en espera que sondean según `poll_after`; las admitidas piden 0,6 asientos ya
tomados por cada uno libre (80 retenciones/s ofrecidas con 50 admisiones/s) y la mitad paga. Subida de 120 s;
ventana de análisis 120–180 s (`-u75` a `-u450`) o 135–250 s (`full`, 10 000 en espera). 3 corridas por nivel.

| Variante | Sondeos/s | Retener (200/201/409) /s | M2 p95 (ms) | Pagos/s | M3 p95 (ms) | Unirse p95 | Sondeo p95 | M16 % |
|---|---|---|---|---|---|---|---|---|
| ×2, tope, u75 | 290 | 72 | 398 [200–1 183] | 21 | 1 119 [693–2 239] | 12 | 10 | 0,0 [0–4,4] |
| ×2, tope, u150 | 400 | 62 | 2 236 [327–3 645] | 17 | 3 144 [903–4 275] | 17 | 14 | 14,7 [0–15,3] |
| ×2, tope, u300 | 547 | 63 | 2 614 [1 230–4 626] | 18 | 3 755 [2 736–4 884] | 40 [34–144] | 29 [22–100] | 14,3 [4,3–23,3] |
| ×2, tope, u450 | 698 | 54 | 3 797 [2 742–3 845] | 16 | 4 354 [3 902–4 413] | 154 [143–344] | 101 [94–221] | 25,9 [17,6–26,4] |
| ×2, tope, full | 1 253 (ofrecidos) | 17 | 606 [581–720] | 5 | 933 [884–1 172] | 8 112 | 6 603 | 0,4 [0–2,2] |
| ×1, tope, u75 | 290 | 35 | 1 741 [1 724–1 869] | 10 | 3 247 [3 241–3 288] | 8 | 7 | 32,1 [30,7–32,9] |
| ×1, tope, full | 1 276 (ofrecidos) | 13 | 831 [687–1 342] | 4 | 1 571 [1 387–1 827] | 10 014 | 6 407 | 0,4 [0–7,6] |
| ×2, sin tope (80/s), u75 | 321 | 0,6 | 7 229 [1 352–8 925] | 0,2 | 4 329 [2 975–6 404] | 28 | 23 | 29,8 [29,3–36,6] |
| ×2, sin tope (80/s), full | 743 | 6 | 23 785 [13 290–41 390] | 2 | 6 521 [6 076–7 257] | 10 650 | 19 800 | 26,1 [22,7–31,4] |

"Retener /s" cuenta solo 200, 201 y 409 (lo que mide M2); los 403 `admission_not_ready` y los 503 van aparte.

**M2, no se cumple.** Solo el nivel más bajo queda dentro en 2 de 3 corridas. Desde 400 sondeos/s el p95 pasa de 2 s
aunque la admisión siga en 50/s. Cada proceso de reservation-service está al 103–106 % de un núcleo en todos los
niveles con tope (u75 y u450), mientras la VM usa de 6 a 11 de las 16 CPU: el límite es la CPU de un proceso de Python
por instancia, que atiende la API y además los consumidores, el relay del outbox, el barrido y el reconciliador. Con
más carga en la fila crecen los 403 `admission_not_ready` (3 040 en una corrida u450): el cliente recibe el pase antes
de que reservation consuma `admission.granted`, porque el consumidor comparte ese núcleo saturado. reservation_db no es
el cuello (≤ 1 núcleo). Con una sola instancia el p95 se triplica; sin tope, la admisión deja entrar hasta 8 500
pases activos y la retención se degrada por completo (p95 de 7 a 41 s), como prevé el SAD para la variante sin tope.

En `full` el p95 (606 ms) es bajo porque llegan pocas retenciones (17/s): la fila está degradada (ver M14) y pocos
admitidos llegan a retener. No demuestra M2.

**M14, no se cumple a 1 000 sondeos/s.** Con 2 réplicas de queue-service (IMP-32) unirse y consultar quedan por debajo
de 200 ms hasta ~550 sondeos/s en las 3 corridas; a ~700/s una corrida da 344 y 221 ms. Con 10 000 en espera
(1 250 sondeos/s ofrecidos) el p95 es de 6 a 10 s, hay 503 y decenas de miles de `404 page not found` (LIM-7) tras
los reinicios de Traefik: el kernel lo mata por memoria (1 o 2 reinicios por corrida `full`, 3 sin tope) y los
api-gateway llegan a su límite de 512 MB (IMP-33). Las réplicas de queue-service están al 84–96 % de un núcleo.

**M3, no se demuestra a 25 pagos/s.** El generador llega a 21 pagos/s en el nivel u75 (la mitad de las retenciones
creadas) con p95 de 0,7 a 2,2 s. En los niveles con más carga el p95 pasa de 3 s a 16–18 pagos/s, por la misma
saturación de reservation.

**M16, no se cumple con carga.** Los 5xx de retener y pagar son 503 por `lock_timeout` o pool agotado y conexiones
cortadas cuando reservation está saturado. Solo el nivel más bajo con dos instancias queda en 0 % (2 de 3 corridas).

### 3.2 E2 — fila llena (clase C, venta sin abrir)

200 cuentas nuevas por segundo durante 60 s: exactamente 3 000 entradas (3 × capacidad) y desde la 3 001,
`503 queue_full`. p95 de la respuesta `queue_full`: 13,3, 14,7 y 21,7 ms; de todas las peticiones, 15,4 ms [15,3–23,4]. **M15 se cumple.**

### 3.3 E1 — últimos asientos (10 repeticiones)

Clase B para a–c, clase C para e. Todas las cuentas pasan por la fila (admisión a 50/s) antes de la ráfaga. La semilla
de cada repetición es fija (`REP`). Consulta de invariantes después de cada corrida: **0 violaciones en las 40**.

| Escenario | Resultado en las 10 repeticiones | Esperado (SAD 6) |
|---|---|---|
| a: 200 cuentas, el mismo bloque de 6 | exactamente un 201 y 199 × 409 en cada una; 6 vendidos (0 si el pago del ganador se rechaza: 3 de 10) | un solo 201 |
| b: 200 bloques aleatorios de 1–6 sobre 10 asientos | de 4 a 10 retenciones creadas, de 1 a 10 vendidos; ningún asiento con dos dueños | sin solapes, ≤ 10 vendidos |
| c: 40 cuentas × 5 intentos simultáneos con la misma clave | una retención por cuenta (40 de 40) (las 5 respuestas 201 de cada cuenta traen la misma retención) | 1 reserva por usuario |
| d: los ganadores pagan dos veces a la vez con la misma clave | el mismo estado final en las dos respuestas siempre; un solo cobro por orden (213 698 cobros, 213 698 órdenes en payment_db al terminar) | 0 cobros duplicados |
| e: 1 500 compradores para 1 000 asientos | vendidos: 988, 979, 1 000, 985, 969, 957, 951, 944, 956, 981; ningún asiento HELD al final; admisión ≤ 50/s y ≤ 1 000 activos | 100 % vendido, nada HELD |

M5, M6 y M15 se cumplen. **M17 no se cumple:** solo la repetición 3 vende el 100 %. En E1 e reservation se satura
(retener p95 1,5 s [1,0–2,3], M16 3,0 % [1,0–7,9], pagar p95 3,5 s): de 9 a 811 pagos por repetición terminan en 503 (la
repetición 3, la única que agota, tuvo 9). Esas retenciones siguen vivas hasta vencer y sus asientos dan 409 a los
demás; los compradores del generador abandonan tras 60 intentos (de 484 a 549 salen por repetición) y cuando los asientos se liberan ya no queda demanda.
La parte "nada HELD tras vencer" sí se cumple en las 10. No se cambió el generador para forzar el agotamiento.

**Ráfaga de 200 retenciones simultáneas (dato complementario de E1, no es M2).** p95 de `POST /v1/holds` con las
200 peticiones liberadas a la vez: 749 ms [686–826] en a, 681 ms [652–954] en b; 573 ms [466–673] en c (200
peticiones de 40 cuentas). Es una ráfaga instantánea, no la tasa sostenida de 50 admitidas/s que define M2.

### 3.4 E3 b y d — fallo durante las retenciones

600 cuentas admitidas retienen a 15/s y repiten con la misma clave ante cualquier error; a la vez llegan cuentas nuevas
a la fila. A los 10 s de carga, `kill -9`; a los 15 s, `docker start`. 3 corridas de cada uno.

- **b (una instancia de reservation):** 5xx solo entre 0,3 y 1,3 s después del `kill` (16 a 19 peticiones, 1,2 %
  [1,0–1,5] de las retenciones; LIM-4). Las 600 repeticiones devuelven la misma retención en las 3 corridas: M6.
  La otra instancia sigue atendiendo; la recuperación queda muy por debajo de los 30 s de M9.
- **d (las dos instancias de queue-service):** nadie puede unirse desde 0,4 s hasta unos 22 s después del `kill`
  (103 a 107 `503`, unos 6 s tras el `docker start`). Las retenciones de quienes ya tenían pase siguen sin errores.
  Es el resultado esperado del SAD ("nadie puede unirse, la navegación sigue"; el catálogo está fuera de alcance).

### 3.5 E3 a — pago incierto (M12)

`bash scripts/verify_h3.sh` el 2026-12-07 con la configuración definitiva (caja negra por el api-gateway, con los
120 s reales; una sola corrida, porque cada una dura unos 3,5 min y no es de carga):

- psp-sim lento (8 s y 140 s): `202 PAYMENT_UNCERTAIN` en 1,1–1,2 s; el cliente sigue con `GET /v1/orders/{id}`.
- El éxito que llega a tiempo da PAID a los 7,7 s; sin respuesta, la orden pasa a EXPIRED_UNPAID a los 117,1 s
  (límite 120 s), el asiento se libera sin contar intento y el éxito tardío se reembolsa (REFUNDED). Ningún ticket
  emitido ni PAID mostrado sin pago confirmado (I5).
- payment-service detenido: 16 × `202 PAYMENT_UNCERTAIN` con p95 de 4,2 s; luego el breaker se abre en las dos
  instancias (503 `payment_unavailable` en 8 ms), las retenciones siguen ACTIVE, los 16 cobros inexistentes pasan a
  PAYMENT_FAILED sin contar intento y, al volver payment, la sonda cierra el breaker y la retención se paga.

**M12 se cumple.**

### 3.6 E6 — retención de 30 s y tres pagos rechazados

100 cuentas retienen con `HOLD_DURATION_SEC=30` sin pagar; otra cuenta pide el mismo asiento antes y después de vencer.
Antes: 409 en las 100. Después: el asiento queda libre en 3,8 s de mediana y 5,1 s como máximo (M8, ≤ 15 s), y
100 de 100 se retienen. Después, con psp-sim al 0 % de aprobación, el tercer pago rechazado termina el pase
(`403 attempts_exhausted` en el siguiente intento, `admission.ended` con `ATTEMPTS_EXHAUSTED`) y la cuenta vuelve a
entrar al final de la fila con una entrada nueva (202). Igual en las 3 corridas. **M8 se cumple.**

## 4. Limitaciones

- **Generador en la misma máquina.** Con cuota de 4 CPU compite con los servicios; en `full` llega al 195 % de un
  núcleo. El SAD 6 prevé una segunda máquina. No se midió con el generador fuera.
- **Mediciones en dos fechas.** La ronda 3 de E2 se reanudó el 2026-12-03 a las 15:47 tras apagar el equipo
  (su primera corrida, u75, es de las 12:29), y E1 se cortó por otro apagado en la e-9: la e-9 y la repetición 10 se
  hicieron el 2026-12-07 con las mismas imágenes y configuración, tras reiniciar los stacks. La e-9 cortada está en
  `descartadas/`.
- **Pocas repeticiones.** Tres por nivel en E2, E3 y E6 (el mínimo pedido): los rangos son amplios (M2 u75 de 200 a
  1 183 ms) y la mediana de tres no es un estimador fino.
- **Fila con carga completa.** Con 10 000 en espera Traefik se reinicia por memoria (IMP-33) y deja `404 page not
  found` en conexiones abiertas (LIM-7); por eso `full` no sirve para medir M2 ni M14 con la carga que pide el SAD.
- **Sin catálogo.** M1 y M4 y la fase de catálogo de E2 están fuera del alcance de este repositorio.
- **M3 a 25 pagos/s** no se alcanzó: la tasa de pago depende de las retenciones creadas, que no llegan a 50/s.

## 5. Optimizaciones propuestas (sin aplicar)

Ninguna se aplicó: las mediciones de este informe son de la configuración definitiva descrita en la sección 1.

1. **Contenedor `reservation-worker`.** Hoy cada instancia de reservation-service corre en un solo proceso la API, el
   consumidor de RabbitMQ, el relay del outbox, el barrido de expiración, el publicador de disponibilidad y los tres
   bucles del reconciliador (`app/main.py`). Con la CPU de ese proceso al 100 %, los mensajes se atrasan (403
   `admission_not_ready`) y las peticiones esperan. Separarlos en un contenedor propio (una réplica, con el lock que
   ya tienen las tareas) deja el núcleo de la API solo para HTTP y permite escalar la API sin multiplicar los bucles.
2. **Quitar el ping previo del pool.** `make_engine` usa `pool_pre_ping=True` (`libs/ticketguard-common/.../db.py`):
   un `SELECT 1` extra por cada transacción. En una red local con PostgreSQL propio basta con `pool_recycle` y el
   manejo de error que ya devuelve 503.
3. **Menos sentencias en `POST /v1/holds`** (`app/holds.py`), sin tocar el `UPDATE ... WHERE status='FREE'` de I1 ni el
   orden de las validaciones: una retención creada hace hoy 16 idas y vueltas a la base (BEGIN, ping, clave, pase,
   intentos, venta, asientos, amigos, reserva, `claims`, el UPDATE, `reservation_seats`, disponibilidad, outbox,
   respuesta guardada y COMMIT). Se pueden unir la consulta de la venta con la de los asientos; la reserva con
   `claims` en una sentencia con CTE que devuelva cuántos beneficiarios entraron; y `reservation_seats`,
   `availability_changes` y el outbox en otra. Con el punto 2 quedan 11. La consulta de intentos debe seguir aparte
   de la del pase: tras esperar su bloqueo hace falta una instantánea nueva.
4. **Reintento en el api-gateway de los GET idempotentes de la fila** (middleware `retry` de Traefik, 1 o 2 intentos,
   solo `GET /v1/queues/...`): cubre el corte de una réplica de queue-service y los 404 de LIM-7 sin que el cliente lo
   note. No se aplica a POST ni DELETE.

### 5.1 Applied in M16 (2026-12-29)

Points 1 to 4 are applied: `reservation-worker`, no pool ping in the API, one statement for the sale and the seats, one
for the reservation and its claims, and one for the seats, the availability note and the outbox message; and a retry of
`GET /v1/queues/...` (it covers a dropped connection, not the 404 of LIM-7). Sections 2 and 3 describe the version before.

E2, class B, 2 instances, window 120–180 s, on the integrated stack (catalog and profile included). **One run per
level**: enough to see the change, not to declare the targets met. That is M10, with three runs per level.

| | u75 before | u75 after | u150 before | u150 after |
|---|---|---|---|---|
| Polls/s | 289 | 289 | 399 | 398 |
| M2: p95 of `POST /v1/holds` (ms) | 1,588 | **78** | 3,181 | **225** |
| Holds created/s | 41.6 | 48.5 | 30.2 | 48.3 |
| M3: p95 of checkout (ms), payments/s | 2,812 at 21.1 | **183** at 24.3 | 4,081 at 16.1 | **740** at 24.2 |
| M16: 5xx in holds and checkout | 6.6 % | **0 %** | 12.7 % | **0 %** |
| 403 `admission_not_ready` | 1,602 | 0 | 3,395 | 0 |
| CPU of each reservation API / worker (% of a core) | 105 / – | 71 / 58 | 103 / – | 79 / 65 |

No invariant was broken. Polling p95 at u150 went from 23 to 64 ms (target: 200).

**Loss of the worker** (`docker kill` for 40 s): the API instances stay healthy; new admissions, expiries and
messages wait, catalog marks availability as stale after 30 s, and everything catches up when it returns.

## 6. Conclusión

Las garantías de corrección se cumplen bajo carga y fallos: ninguna sobreventa ni efecto duplicado (M5, M6), admisión
siempre dentro de la tasa y el tope (M15), asientos liberados a tiempo (M8). Los objetivos de rendimiento con el pico
completo del SAD no se cumplen en este equipo: M2, M14 a 1 000 sondeos/s, M3 a 25 pagos/s y M16. El límite medido es
la CPU de un proceso por instancia de reservation-service (y la memoria de los gateways con la carga completa de la
fila), no la base de datos; las optimizaciones de la sección 5 atacan ese punto.
