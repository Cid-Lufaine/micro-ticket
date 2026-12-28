@echo off
rem TicketGuard: detiene los dos stacks. Conserva los datos (cuentas, compras, eventos).
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - detener
docker compose --env-file .env -f deploy\event\compose.yaml down
docker compose --env-file .env -f deploy\platform\compose.yaml down
echo TicketGuard detenido. Los datos se conservan; iniciar.cmd lo vuelve a arrancar.
timeout /t 5 >nul
