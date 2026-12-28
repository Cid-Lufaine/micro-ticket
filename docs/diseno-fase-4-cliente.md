# Diseño — Cliente web (Fase 4)

Páginas HTML separadas en `web-client/public`, módulos ES sin framework, servidas por nginx detrás de Traefik.
El estado va en `sessionStorage` (una pestaña, un usuario); al refrescar se recupera de los servicios.

| Pantalla | Llamadas | Salidas |
|---|---|---|
| `/` usuario de demostración | `demo.json` | fila o mis tickets |
| `/queue.html` posición y próxima consulta | `POST`, `GET` (cada `poll_after`), `DELETE entries` | ADMITTED → asientos; `queue_full` → `queue-full.html`; final → motivo y reingreso |
| `/seats.html` 1–6 contiguos, persona por asiento, tiempo de inactividad | `POST /v1/holds`, `GET holds?status=active` | 200/201 → pago; pase terminado → fila |
| `/checkout.html` cuenta regresiva, pagar, cancelar | `POST checkout`, `DELETE hold` | 200/202 → orden; 402 → asientos, o fila sin intentos |
| `/order.html` orden incierta o resultado | `GET order` (cada `retry_after`) | éxito solo con PAID |
| `/tickets.html` a mi nombre / los que pagué | `GET /v1/tickets?role=` | |

Reglas:
- Una `Idempotency-Key` por operación y cuerpo; se conserva hasta una respuesta definitiva y la usan los reintentos.
- 503, 429 y sin respuesta (5 s): aviso con cuenta atrás de `Retry-After`. Las consultas se repiten solas; una compra
  solo se repite si el usuario pulsa "Reintentar".
- Respuesta perdida (S3): antes de repetir se consulta la retención activa o su orden.
- Pase terminado para reservation y aún ADMITTED en queue-service: la pantalla de espera ignora ese pase hasta que cambie.
