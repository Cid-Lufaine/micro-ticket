@echo off
rem TicketGuard: double click to start the demo on Windows (Docker Desktop).
rem Starts Docker if needed, creates .env if missing, starts both stacks (the seeder creates the
rem test data the first time) and opens https://localhost.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - start

where docker >nul 2>&1
if errorlevel 1 (
  echo Docker was not found. Install Docker Desktop: https://www.docker.com/products/docker-desktop/
  goto :failed
)

docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready
echo Starting Docker Desktop...
docker desktop start >nul 2>&1
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe" start "" "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
  if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
)
set /a waited=0
:wait_docker
docker info >nul 2>&1
if not errorlevel 1 goto :docker_ready
set /a waited+=5
if %waited% geq 180 (
  echo Docker did not answer in 3 minutes. Open Docker Desktop by hand and run start.cmd again.
  goto :failed
)
timeout /t 5 /nobreak >nul
goto :wait_docker

:docker_ready
echo Docker ready.

if not exist .env (
  echo Creating .env with random secrets...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$c=[char[]]((48..57)+(65..90)+(97..122)); $l = Get-Content -Encoding UTF8 .env.example | ForEach-Object { if ($_ -match '^([A-Z_]+)=change-me') { $matches[1] + '=' + (-join (1..40 | ForEach-Object { $c | Get-Random })) } else { $_ } }; [IO.File]::WriteAllLines((Join-Path (Get-Location) '.env'), [string[]]$l, (New-Object Text.UTF8Encoding $false))"
  if errorlevel 1 goto :failed
)

docker network inspect ticketguard-link >nul 2>&1 || docker network create ticketguard-link >nul
if errorlevel 1 goto :failed

rem The seeder runs once per start: a new container so that its log is only of this start.
docker rm -f ticketguard-platform-seeder-1 >nul 2>&1
echo Starting the platform stack (the first time takes several minutes: it builds the images)...
docker compose --env-file .env -f deploy\platform\compose.yaml up -d --build --wait --wait-timeout 300
if errorlevel 1 goto :failed
echo Starting the event stack...
docker compose --env-file .env -f deploy\event\compose.yaml up -d --build --wait --wait-timeout 300
if errorlevel 1 goto :failed

echo Waiting for the seeder (test data)...
docker wait ticketguard-platform-seeder-1 >nul
docker logs ticketguard-platform-seeder-1

echo.
echo Ready. Shop: https://localhost   Grafana: http://127.0.0.1:3000
echo Test accounts and password: see README.md. To stop: stop.cmd
start "" https://localhost
timeout /t 10 >nul
exit /b 0

:failed
echo.
echo TicketGuard could not start. Check the message above.
pause
exit /b 1
