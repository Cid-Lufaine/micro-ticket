# Instrucciones de las etapas 1 y 2 (copia del prompt del 2026-12-03)

Consultar este archivo al empezar, al terminar y en cada cambio de etapa.

Contexto: el repositorio es solo local (no configures remotos ni intentes push). Trabaja en dos etapas, en orden. Si hay corridas de carga en curso, espera a que terminen antes de cambiar nada.

ETAPA 1 — Cerrar la Fase 5
1. Objetivo de M2 en la demo: p95 de POST /v1/holds ≤ 600 ms con hasta 50 retenciones admitidas/s, incluyendo los 409 (los 800 ms son del contexto real). Revisa que IMP, el informe y los scripts de análisis usen 600 ms.
2. Termina las corridas pendientes con la configuración definitiva (2 réplicas de queue-service, gateways a 512 MB): comprobación de IMP-33, E2 con reservation ×1 y sin tope, 10 repeticiones de E1, y E3 b, E3 d y E6. Mínimo 3 repeticiones por nivel en las mediciones finales. Con el equipo conectado a la corriente; si está con batería, detente y avísame.
3. Escribe docs/resultados-fase-5.md: cada objetivo M con su resultado, si se cumple o no y por qué, el máximo sostenido medido, el entorno (16 CPU lógicas, 8 núcleos físicos, 31 GiB, generador en la misma máquina con cuota de CPU) y las limitaciones. Presenta la ráfaga de 200 simultáneas como dato complementario de E1, no como M2. No ajustes umbrales para que pasen.
4. Incluye en el informe, como propuesta sin aplicar, las optimizaciones de reservation: separar consumidores, outbox, barrido y reconciliador en un contenedor reservation-worker; quitar el ping previo del pool; reducir las sentencias de POST /v1/holds sin tocar el UPDATE ... WHERE status='FREE'; reintento en el api-gateway de los GET idempotentes de la fila.
5. Marca las casillas de la Fase 5 en el plan, actualiza docs/progreso.md, haz commit, integra fase-5-validacion en main y crea el respaldo: git bundle create D:/respaldos/ticketguard.bundle --all (crea la carpeta si no existe).

ETAPA 2 — Fase 6: auth-service y demo lista para usar
Rama fase-6-auth. Escribe primero el diseño en docs/diseno-fase-6-auth.md y continúa sin esperar mi aprobación, salvo que una decisión contradiga el SAD; en ese caso detente y pregúntame.
1. auth-service según el SAD (UC03 a UC05, 3.2, 4.5, ADR-14): register, login, refresh con rotación, password-reset y su confirmación, cambio de contraseña y /.well-known/jwks.json. Argon2id; access token de 15 min y refresh token de 7 días; base auth_db propia en su red privada; publica user.registered por outbox; la verificación de correo se da por hecha y los correos (reset, verificación) se escriben en un log; límite de peticiones en login y password-reset (429). Registra las decisiones nuevas en docs/decisiones-fila-venta.md.
2. queue-service y reservation-service siguen leyendo el JWT como ahora (sin verificar la firma, SAD 4.5). El generador de tokens queda solo para las pruebas de carga.
3. Cliente web: pantallas de registro, inicio de sesión y recuperación de contraseña; renovación automática del access token con el refresh token sin interrumpir al usuario; nombre del usuario y cierre de sesión en la cabecera. Si el refresh token vence, vuelve a la pantalla de login.
4. Seeder automático: al arrancar, si las bases están vacías, crea a través de auth-service cuentas de prueba con nombres legibles y contraseñas conocidas, al menos una con rol manager, sus amistades (con más de 24 h), y varios eventos en distintas ciudades y clases de sala con fechas de venta relativas al momento del arranque: uno ya a la venta, uno que abre a los 3 minutos (para ver la fila) y uno más adelante. Añade un comando para reiniciar los datos.
5. iniciar.cmd en la raíz, para doble clic en Windows: arranca Docker Desktop si está cerrado y espera a que esté listo, levanta los dos stacks, ejecuta el seeder si hace falta y abre https://localhost. Añade también detener.cmd.
6. README: cómo arrancar y detener, cómo reiniciar los datos, la lista de cuentas de prueba con sus contraseñas, las URLs (tienda y Grafana) y qué archivos editar para cambiar la interfaz (y si basta con recargar el navegador o hay que reconstruir algún contenedor).
7. Verificación: pruebas de auth-service; M20 (p95 de login ≤ 500 ms a 20 logins/s); flujo completo en el navegador desde el registro hasta la compra; un usuario sin verificar no puede entrar a la fila (R2); regresión H1 a H4 y consulta de invariantes.
8. Actualiza el plan y docs/progreso.md, haz commit, integra fase-6-auth en main y vuelve a crear el respaldo con git bundle.

Al terminar cada etapa, dame un resumen corto: qué quedó hecho, resultados de verificación, decisiones que debo revisar y cualquier cosa pendiente.

Además, genera una copia de este prompt para que puedas consultarlo cada que se realice un cambio de etapa.
