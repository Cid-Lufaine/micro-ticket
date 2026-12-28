# Diseño — auth-service y demo lista para usar (Fase 6)

Base: SAD UC03–UC05, 3.2 (API de auth-service), 3.4 (`user.registered`), 4.5, ADR-14, tabla 2.4 (auth-service 1
instancia, 384 MB; auth_db propia) y M20. Las decisiones nuevas van en `docs/decisiones-fila-venta.md` (IMP-35 en
adelante). Ninguna contradice el SAD; las que lo amplían se marcan como aditivas.

## 1. auth-service

Python 3.12 + FastAPI, misma base que payment-service (`ticketguard-common`: errores RFC 9457, logs, métricas,
outbox SQL, `/health/live` y `/health/ready`). Una instancia en el stack platform, red `app` y red privada `auth_data`
con su `auth-db` (PostgreSQL 16). Migraciones con Alembic en un contenedor de un solo uso (`auth-migrate`).

### 1.1 API pública (SAD 3.2), por api-gateway en `/v1/auth` y `/.well-known/jwks.json`

| Operación | Cuerpo | Respuestas |
|---|---|---|
| `POST /v1/auth/register` | `email`, `password` | 201 cuenta (`user_id`, `email`, `role`, `verified`); 409 `email_taken`; 422 |
| `POST /v1/auth/login` | `email`, `password` | 200 `access_token`, `refresh_token`, `token_type`, `expires_in`, `refresh_expires_in`, `user`; 401 `invalid_credentials`; 429 |
| `POST /v1/auth/refresh` | `refresh_token` | 200 igual que login, con un refresh token nuevo; 401 `invalid_refresh_token` |
| `POST /v1/auth/logout` (aditivo) | `refresh_token` | 204 siempre (revoca la familia si existe) |
| `POST /v1/auth/password-reset` | `email` | 202 siempre, exista o no; 429 |
| `POST /v1/auth/password-reset/confirm` | `token`, `password` | 204; 410 `token_expired` (vencido, usado o desconocido); 422 |
| `POST /v1/auth/password` | `current_password`, `password` (con access token) | 204; 401 `invalid_credentials`; 422 |
| `GET /.well-known/jwks.json` | — | 200 claves públicas RS256 (publicadas, no usadas en la demo) |

`user` en la respuesta de login es aditivo (`user_id`, `email`, `role`, `verified`): el cliente lo usa para la
cabecera sin decodificar el token.

### 1.2 Tokens

- **Access token:** JWT RS256 de 15 min. Cabecera `kid`. Claims: `iss` (`ticketguard-auth`), `sub` y `user_id`
  (el mismo UUID), `role` (`user` | `manager`), `verified`, `iat`, `exp`, `jti`. Son los claims que ya leen queue y
  reservation (`ticketguard_common.auth.current_user`): **no cambian** y siguen sin verificar la firma (SAD 4.5).
- **Clave:** RSA 2048 generada por auth-service la primera vez que la necesita y guardada en auth_db (la clave privada
  solo existe en auth-service y su base, SAD 4.5). El JWKS publica la clave activa.
- **Refresh token:** valor opaco de 256 bits (base64url), 7 días. Se guarda su SHA-256, nunca el valor. Cada uso lo
  rota (el viejo queda usado y apunta al nuevo); repetir uno ya usado revoca toda su familia (robo probable) y da 401.
- El generador de tokens (`scripts/token_stub.py`) queda solo para las pruebas de carga y los hitos H1–H3.

### 1.3 Contraseñas y cuentas

- Argon2id (`argon2-cffi`) con los parámetros mínimos de OWASP: m = 19 MiB, t = 2, p = 1. El hash corre en un hilo
  (libera el GIL) con un máximo de 8 a la vez: 8 × 19 MiB caben en los 384 MB del contenedor (tabla 2.4). Si los
  parámetros cambian, el hash se rehace en el siguiente login correcto.
- Correo normalizado (sin espacios, minúsculas), único. Contraseña de 8 a 128 caracteres, sin reglas de composición
  (NIST 800-63B).
- Login con correo inexistente: se calcula un hash de todas formas (mismo tiempo que uno real) y 401.
- Registro: la verificación del correo se da por hecha (SAD 1.2): `verified_at = now()`, rol `user`. El "correo" de
  verificación se escribe en el log. Publica `user.registered` (`user_id`, `email`, `role`, `registered_at`) por el
  outbox, en la misma transacción. En este repositorio nadie lo consume (profile está fuera de alcance): sin cola
  enlazada, el broker lo descarta.
- **Cuentas especiales (aditivo):** `POST /internal/v1/accounts` con token de servicio (`aud` auth-service, scope
  `accounts:seed`, como `/internal` de payment) crea cuentas con rol `manager` o sin verificar. Solo lo usa el seeder;
  el api-gateway no la enruta.

### 1.4 Recuperación y cambio de contraseña

- `password-reset`: token opaco de un solo uso, 30 min, guardado como SHA-256. El enlace
  `https://localhost/reset.html?token=...` se escribe en el log de auth-service (logger `ticketguard.mail`).
  Respuesta 202 aunque el correo no exista.
- `confirm`: cambia el hash, marca el token usado y revoca todos los refresh tokens de la cuenta.
- `password` (cambio con la contraseña actual): igual, revoca todos los refresh tokens. El cliente vuelve a iniciar
  sesión con la contraseña nueva sin pedírsela al usuario.

### 1.5 Límites (429 `too_many_requests` con `Retry-After`)

En memoria de la instancia (el SAD prevé una), ventana deslizante:
- Login: 5 fallos por correo en 15 min bloquean ese correo hasta que salga el más antiguo; además, 30 intentos por
  correo por minuto.
- Password-reset: 3 por correo por hora.

No se limita por IP: detrás de Traefik todas las peticiones llegan del gateway, y el generador de M20 sale de una sola
IP. El api-gateway no aplica a `/v1/auth` su límite por `Authorization` (login no lleva esa cabecera).

### 1.6 Datos (auth_db)

`accounts` (id, email único, password_hash, role, verified_at, created_at, password_changed_at),
`refresh_tokens` (id, account_id, family_id, token_hash único, created_at, expires_at, used_at, revoked_at),
`password_resets` (token_hash, account_id, created_at, expires_at, used_at), `signing_keys` (kid, private_pem,
public_jwk, created_at), `outbox`. Una tarea de fondo borra cada hora los refresh tokens y enlaces vencidos hace más
de 1 día.

## 2. queue y reservation

Sin cambios de código: siguen leyendo `user_id`, `role`, `verified` y `exp` del payload (SAD 4.5). R2 ya se cumple con
`verified=false` → `403 account_not_verified` al unirse a la fila.

## 3. Cliente web

- Pantallas nuevas: `login.html`, `register.html`, `forgot.html` (pedir enlace) y `reset.html?token=` (nueva
  contraseña), y `account.html` (cambiar contraseña). Cabecera en todas: nombre del usuario, "Mi cuenta" y
  "Cerrar sesión".
- Sesión en `sessionStorage` (por pestaña, como en la Fase 4: dos usuarios en dos pestañas): access token, refresh
  token, sus vencimientos y `user`.
- Renovación: antes de cada llamada, si al access token le quedan menos de 60 s, se renueva (una sola renovación a la
  vez aunque haya llamadas en paralelo). Si una llamada responde 401, se renueva y se repite una vez. Si el refresh token
  vence o es rechazado, se borra la sesión y se va a `login.html?next=<página>`.
- `demo.json` ya no lleva tokens: simula catalog (varios eventos con ciudad, clase de sala y plano) y profile (nombre y
  amigos por `user_id`). El inicio lista los eventos con su estado (a la venta, abre en mm:ss, próximamente). El nombre
  de la cabecera sale del perfil simulado y, si no hay, de la parte local del correo.

## 4. Seeder

`scripts/seeder.py`, servicio `seeder` del stack platform (imagen `tools`, un solo uso) que arranca después de
auth-service y RabbitMQ:
1. Si la cuenta del manager ya inicia sesión, no hace nada (las bases tienen datos).
2. Si no: crea por auth-service 12 compradores con nombres legibles en dos grupos de amigos de 6, una cuenta sin
   verificar y un manager (por la ruta interna); publica sus amistades con `since` de hace 30 días (más de 24 h, R4) y
   tres eventos con fechas relativas al arranque: uno ya a la venta (clase C, Monterrey), uno que abre a los 3 minutos
   (clase B, Ciudad de México) y uno que abre en 2 horas (clase C, Guadalajara). Escribe `demo.json`.
- Las colas de queue y reservation existen desde que arranca RabbitMQ (`definitions.json`): los mensajes esperan aunque
  el stack event arranque después.
- `seeder.py event --opens-in N`: añade un evento nuevo al catálogo (lo usa H4, porque cada persona solo puede comprar
  un ticket por evento).
- Reinicio de datos: `reiniciar-datos.cmd` / `deploy/reset-data.sh` baja los dos stacks con sus volúmenes y los vuelve
  a levantar; el seeder crea todo de nuevo con fechas relativas al nuevo arranque.

Contraseña de todas las cuentas de prueba: `TicketGuard2026`.

## 5. Arranque en Windows

- `iniciar.cmd`: arranca Docker Desktop si no responde y espera hasta 3 min; si falta `.env` lo crea desde
  `.env.example` con secretos aleatorios; crea la red `ticketguard-link`; levanta platform (incluye el seeder) y event
  con `--wait`; abre `https://localhost`.
- `detener.cmd`: baja los dos stacks conservando los datos.

## 6. Verificación

- Pruebas de auth-service contra PostgreSQL real (`services/auth-service/compose.test.yaml`): registro y duplicado,
  login y fallo, claims y firma contra el JWKS, rotación y reutilización del refresh token, logout, reset (un solo uso,
  vencido), cambio de contraseña, límites 429, ruta interna con y sin scope, outbox de `user.registered` validado contra
  su JSON Schema, contrato OpenAPI.
- M20: `tests/load/e20.py` (Locust), 20 logins/s durante 2 min sobre 200 cuentas; p95 ≤ 500 ms; 3 corridas.
- Navegador (`tests/e2e/h6.py`, `scripts/verify_h6.sh`): registro → login → fila → asientos → pago → mis tickets;
  la cuenta sin verificar recibe "no está verificada" al unirse (R2); recuperación de contraseña con el enlace del log;
  renovación del token sin interrumpir (la prueba adelanta el vencimiento guardado en la pestaña y sustituye el access token por uno vencido); cierre de sesión.
- Regresión: H1 a H4 (H4 adaptado al inicio de sesión) y consulta de invariantes.
