# Progreso — Fase 6

Fase 6 terminada el 2026-12-07 en la rama `fase-6-auth`. **H6 cumplido** (`bash scripts/verify_h6.sh`). Diseño en
`docs/diseno-fase-6-auth.md`; decisiones nuevas IMP-35 a IMP-44 en `docs/decisiones-fila-venta.md`.

- **auth-service** (UC03–UC05): registro, login, refresh con rotación y detección de reuso, logout, recuperación y
  cambio de contraseña, JWKS. RS256, Argon2id (m = 19 MiB, t = 2), access 15 min, refresh 7 días, `auth_db` propia en
  red interna, `user.registered` por outbox, correos al log, 429 en login y recuperación.
- **Cliente web:** eventos, inicio de sesión, registro, recuperación, «Mi cuenta»; renovación del token sin interrumpir;
  nombre y cierre de sesión en la cabecera; vuelta al login si vence el refresh.
- **Demo lista para usar:** seeder automático (14 cuentas con contraseña `TicketGuard2026`, gerente, cuenta sin
  verificar, amistades de 30 días, 3 eventos con apertura ya, a los 3 min y a las 2 h), `deploy/reset-data.sh`,
  `iniciar.cmd`, `detener.cmd`, `reiniciar-datos.cmd`, README nuevo.

## Verificación

| Prueba | Resultado |
|---|---|
| Pruebas: common, auth, queue, reservation, payment, scripts | 92, 17, 41, 97, 10, 6; sin fallos |
| M20: p95 de login a 20/s (3 corridas, con corriente) | 134, 131 y 143 ms (meta ≤ 500); 0 errores, 0 reinicios |
| H6: registro → compra en el navegador, renovación, R2, recuperación | verificado |
| Regresión H0, H1, H2, H3, H4 e invariantes | verificados; sin violaciones |
| `iniciar.cmd` y `deploy/reset-data.sh` | arrancan y siembran desde cero en ~1 min (imágenes ya construidas) |

M20 descubrió que la memoria de Argon2id quedaba retenida por glibc y auth-service llegaba al límite de 384 MB
(4 reinicios, 10 % de 503 en la primera corrida); se corrigió en la imagen (IMP-38) y el pico bajó a ~225 MB.
H0 fallaba desde la Fase 5 por el proxy de logs sin health check; `verify_h0.sh` acepta ahora los proxies y el seeder.

## Pendiente

- `iniciar.cmd` se probó con Docker Desktop cerrado (lo abre y espera); no en un equipo sin imágenes construidas.
- Rotación de la clave de firma y límites de auth compartidos entre instancias quedan fuera (IMP-35, IMP-39).
