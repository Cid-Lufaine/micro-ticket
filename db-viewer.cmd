@echo off
rem Development database viewer (Adminer on 127.0.0.1). Needs TicketGuard running (iniciar.cmd).
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - database viewer
set "BASH=%ProgramFiles%\Git\bin\bash.exe"
if not exist "%BASH%" (
  echo Git Bash was not found at "%BASH%". Run: bash deploy/dev-tools/up.sh
  pause
  exit /b 1
)
"%BASH%" deploy/dev-tools/up.sh
if errorlevel 1 ( pause & exit /b 1 )
for /f "tokens=2 delims==" %%p in ('findstr /b "DB_VIEWER_PORT=" .env 2^>nul') do set "PORT=%%p"
if not defined PORT set "PORT=8081"
start "" "http://127.0.0.1:%PORT%/"
echo.
echo Keep this window to read the passwords. Close it when done; the viewer keeps running until
echo you run: bash deploy/dev-tools/down.sh
pause
