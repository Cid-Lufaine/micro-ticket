@echo off
rem TicketGuard: borra TODOS los datos (cuentas, compras, filas, metricas) y arranca de cero.
rem El seeder vuelve a crear las cuentas de prueba y los eventos con fechas relativas a este arranque.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - reiniciar datos
choice /m "Se borraran todas las cuentas, compras y eventos. Continuar"
if errorlevel 2 exit /b 0
docker compose --env-file .env -f deploy\event\compose.yaml down -v
docker compose --env-file .env -f deploy\platform\compose.yaml down -v
call "%~dp0iniciar.cmd"
