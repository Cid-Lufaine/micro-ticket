@echo off
rem TicketGuard: doble clic para arrancar la demo en Windows (Docker Desktop).
rem Arranca Docker si hace falta, crea .env si no existe, levanta los dos stacks (el seeder crea los
rem datos de prueba la primera vez) y abre https://localhost.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - arranque

where docker >nul 2>&1
if errorlevel 1 (
  echo No se encontro Docker. Instala Docker Desktop: https://www.docker.com/products/docker-desktop/
  goto :fallo
)

docker info >nul 2>&1
if not errorlevel 1 goto :docker_listo
echo Iniciando Docker Desktop...
docker desktop start >nul 2>&1
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe" start "" "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
  if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
)
set /a espera=0
:esperar_docker
docker info >nul 2>&1
if not errorlevel 1 goto :docker_listo
set /a espera+=5
if %espera% geq 180 (
  echo Docker no respondio en 3 minutos. Abre Docker Desktop a mano y vuelve a ejecutar iniciar.cmd.
  goto :fallo
)
timeout /t 5 /nobreak >nul
goto :esperar_docker

:docker_listo
echo Docker listo.

if not exist .env (
  echo Creando .env con secretos aleatorios...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$c=[char[]]((48..57)+(65..90)+(97..122)); $l = Get-Content -Encoding UTF8 .env.example | ForEach-Object { if ($_ -match '^([A-Z_]+)=change-me') { $matches[1] + '=' + (-join (1..40 | ForEach-Object { $c | Get-Random })) } else { $_ } }; [IO.File]::WriteAllLines((Join-Path (Get-Location) '.env'), [string[]]$l, (New-Object Text.UTF8Encoding $false))"
  if errorlevel 1 goto :fallo
)

docker network inspect ticketguard-link >nul 2>&1 || docker network create ticketguard-link >nul
if errorlevel 1 goto :fallo

rem El seeder corre una vez por arranque: contenedor nuevo para que su log sea solo de este arranque.
docker rm -f ticketguard-platform-seeder-1 >nul 2>&1
echo Levantando el stack platform (la primera vez tarda varios minutos: construye las imagenes)...
docker compose --env-file .env -f deploy\platform\compose.yaml up -d --build --wait --wait-timeout 300
if errorlevel 1 goto :fallo
echo Levantando el stack event...
docker compose --env-file .env -f deploy\event\compose.yaml up -d --build --wait --wait-timeout 300
if errorlevel 1 goto :fallo

echo Esperando al seeder (datos de prueba)...
docker wait ticketguard-platform-seeder-1 >nul
docker logs ticketguard-platform-seeder-1

echo.
echo Listo. Tienda: https://localhost   Grafana: http://127.0.0.1:3000
echo Cuentas de prueba y contrasena: ver README.md. Para detener: detener.cmd
start "" https://localhost
timeout /t 10 >nul
exit /b 0

:fallo
echo.
echo No se pudo arrancar TicketGuard. Revisa el mensaje de arriba.
pause
exit /b 1
