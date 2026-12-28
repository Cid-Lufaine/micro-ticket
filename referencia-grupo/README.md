# Material de referencia del repo del grupo

Copiado sin cambios de `git.timewire.fr/torineos/Microservices_tickets` para portar lo útil a la estructura
del proyecto. Se borra cuando esté portado.

| Archivo | Origen | Destino previsto |
|---|---|---|
| `web-client-p4/` | rama `p4-services` (mike) | Pantallas de perfil, amigos y operador → `web-client/` |
| `seed-usuarios-p4.py` | rama `p4-services` | Usuarios con perfiles y amistades → `scripts/` |
| `.drone.yml` | rama `main` | Ya usado como base de `.github/workflows/ci.yml` |
| `AGENTS.md`, `PROJECT_REQUIREMENTS.md` | rama `p4-services` | Consulta |

La página de catálogo de Tzyy (`catalog/index.html`, rama `feat/catalog-service`) ya es la portada de `web-client/` (2026-12-28).

Los servicios del grupo que se conservan ya están en `services/`:
`catalog-service` (rama `feat/catalog-service`, Tzyy Shyuan Yang) y `profile-service` (rama `p4-services`).
Ver `docs/inventario-integracion.md`.
