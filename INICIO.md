# Guía de inicio — TicketGuard

> **Outdated (pre-integration).** The current setup instructions are in `README.md` → "Setting up a local test
> environment". This guide still describes the stubbed catalog/profile and old event names; it will be merged into
> the README when the docs are translated.

Esta guía lleva a alguien que acaba de recibir el proyecto desde cero hasta una compra de prueba en el navegador.
Para la referencia completa (direcciones, cuentas, pruebas, cómo cambiar la interfaz) ver `README.md`.

## 1. Qué es

Plataforma de venta de tickets para conciertos con **fila virtual** en la apertura de la venta y política
anti-reventa, hecha con microservicios:

| Servicio              | Qué hace                                                        |
|-----------------------|-----------------------------------------------------------------|
| `queue-service`       | Fila virtual y pases de admisión (Redis)                        |
| `reservation-service` | Retención de asientos, órdenes y tickets (PostgreSQL, 2 réplicas) |
| `payment-service`     | Cobros e idempotencia (PostgreSQL)                              |
| `psp-sim`             | Pasarela de pago simulada                                       |
| `auth-service`        | Cuentas, inicio de sesión y tokens JWT                          |
| `web-client`          | Tienda en HTML + JS servida por nginx                           |

Catalog y profile están fuera del alcance: los simulan scripts de `scripts/`. Todo corre en Docker: **no hace
falta instalar Python, PostgreSQL ni Redis**.

## 2. Requisitos

- **Docker Desktop** (Windows o Mac) o Docker Engine 24+ con Compose v2 (Linux).
- Mínimo 4 vCPU y 8 GB de RAM asignados a Docker (16 GB para las pruebas de carga).
- Puertos libres: 80 y 443 (tienda) y 3000 (Grafana, solo local).
- **Git**. En Windows, Git for Windows incluye **Git Bash**, que hace falta para los scripts `.sh`.

## 3. Obtener el código

```bash
git clone <url-del-repositorio-compartido> ticketguard
cd ticketguard
```

El repositorio **no incluye** `.env` (secretos) ni datos generados: cada persona crea los suyos al arrancar.

## 4. Primer arranque

### Windows

Doble clic en **`iniciar.cmd`**. El script:

1. abre Docker Desktop si está cerrado y espera a que responda;
2. crea `.env` con contraseñas aleatorias (solo si no existe);
3. construye las imágenes y levanta los dos stacks (`platform` y `event`);
4. crea las cuentas y eventos de prueba la primera vez;
5. abre <https://localhost>.

**La primera vez tarda varios minutos** porque construye las imágenes. Las siguientes, menos de un minuto.

### Git Bash, Linux o Mac

```bash
cp .env.example .env     # solo la primera vez
# editar .env: cambiar cada valor change-me por una contraseña (solo letras y números, >= 32 en SERVICE_TOKEN_SECRET)
bash deploy/up.sh
```

### Comprobar que todo está arriba

```bash
bash scripts/verify_h0.sh
```

Debe terminar sin errores: revisa que todos los contenedores de los dos stacks estén sanos y que la mensajería funcione.

## 5. Primera compra de prueba

1. Abrir <https://localhost>. El certificado es autofirmado: aceptarlo una vez en el navegador.
2. Iniciar sesión con **`ana@ticketguard.test`** y contraseña **`TicketGuard2026`** (todas las cuentas de
   prueba usan esa contraseña; la lista completa está en `README.md`).
3. En **Noche de Rock** (ya a la venta) pulsar **Hacer fila**. Con poca gente, el pase llega en segundos.
4. Elegir asientos en el mapa (hasta 6; se pueden asignar a amigos), pagar en el checkout (el PSP simulado
   aprueba) y ver el ticket en **Mis tickets**.

Para probar a la vez con varias cuentas, usar una pestaña por cuenta: la sesión es por pestaña.

## 6. Crear eventos de prueba

Los eventos iniciales tienen fechas relativas al primer arranque. Para crear uno nuevo eligiendo cuándo abre
la fila y cuándo empieza la venta (segundos desde ahora):

```bash
bash scripts/nuevo-evento.sh <seg_fila> <seg_venta> [ciudad]

bash scripts/nuevo-evento.sh 0 3600      # fila abierta ya, venta en 1 hora
bash scripts/nuevo-evento.sh 60 300      # fila en 1 minuto, venta en 5 minutos
bash scripts/nuevo-evento.sh 0 40        # fila abierta ya, venta en 40 segundos
```

`seg_fila` no puede ser mayor que `seg_venta`. El evento aparece al principio de la tienda al recargar.
Con `bash scripts/run.sh seeder event --opens-in N` la fila abre 15 minutos antes de la venta
(`QUEUE_OPENS_BEFORE_SALE_MIN` en `.env`).

Mientras la venta no empieza, quien hace fila conserva su lugar; al llegar la hora, la fila admite por orden.

## 7. Detener y reiniciar

| Acción                       | Windows                | Git Bash / Linux             |
|------------------------------|------------------------|------------------------------|
| Detener (conserva los datos) | `detener.cmd`          | `bash deploy/down.sh`        |
| Borrar todo y empezar de cero | `reiniciar-datos.cmd` | `bash deploy/reset-data.sh`  |
| Aplicar cambios en un servicio | `iniciar.cmd`        | `bash deploy/up.sh`          |

Los cambios en `web-client/public` se ven al recargar el navegador, sin reiniciar nada.

## 8. Pruebas

```bash
# Un servicio (contra bases reales en contenedores)
docker compose -f services/queue-service/compose.test.yaml run --rm --build tests
docker compose -f services/queue-service/compose.test.yaml down -v

# Scripts y simuladores
bash scripts/run.sh test
```

Servicios con pruebas: `auth-service`, `queue-service`, `reservation-service`, `payment-service` y
`libs/ticketguard-common`. Los hitos H0–H6 y las pruebas de carga están en `README.md`.

## 9. Problemas frecuentes

| Síntoma                                         | Solución |
|-------------------------------------------------|----------|
| `Falta .env`                                    | `cp .env.example .env` y cambiar los `change-me`, o usar `iniciar.cmd`. |
| Puerto 80/443 ocupado                           | Cambiar `EDGE_HTTP_PORT` y `EDGE_HTTPS_PORT` en `.env`; la tienda queda en `https://localhost:<puerto>`. |
| Error de autenticación en Postgres tras cambiar `.env` | Las bases conservan la contraseña con la que se crearon: `reiniciar-datos.cmd` / `bash deploy/reset-data.sh`. |
| `$'\r': command not found` en un `.sh`          | El archivo quedó con finales CRLF (p. ej. lo guardó un editor). `.gitattributes` fuerza LF al clonar; para arreglarlo: `sed -i 's/\r$//' <archivo>.sh`. |
| La primera página da `404 page not found`       | Traefik aún cargaba rutas: esperar unos segundos y recargar. |
| Contenedores que se reinician o van muy lentos  | Dar más memoria a Docker Desktop (Settings → Resources). |
| No llega el correo de recuperación              | No se envían correos: `docker logs ticketguard-platform-auth-service-1 2>&1 \| grep reset.html`. |

## 10. Para seguir desarrollando

Leer en este orden:

1. `docs/SAD-v1.5.pdf` — arquitectura (fuente de verdad).
2. `docs/decisiones-fila-venta.md` — lo que corrige o concreta el SAD (decisiones D*, IMP-*, limitaciones LIM-*).
3. `docs/plan-venta-y-fila-virtual.md` y `docs/progreso.md` — fases y estado.
4. `docs/diseno-fase-*.md` — diseño de cada servicio.
5. `CLAUDE.md` — reglas de arquitectura que no se negocian (útil también para quien use Claude Code).

Reglas básicas para colaborar:

- **Nunca subir `.env`** ni archivos de `web-client/public/demo/` o `scripts/out/` (ya están en `.gitignore`).
- Contratos en `contracts/` (OpenAPI y JSON Schema): un cambio incompatible exige nueva versión.
- Cada cambio de código, con sus pruebas; las de concurrencia contra PostgreSQL real.
- Mensajes de commit en español, cortos y en imperativo.
