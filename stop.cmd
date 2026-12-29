@echo off
rem TicketGuard: stops both stacks. Keeps the data (accounts, purchases, events).
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - stop
docker compose --env-file .env -f deploy\event\compose.yaml down
docker compose --env-file .env -f deploy\platform\compose.yaml down
echo TicketGuard stopped. The data is kept; start.cmd starts it again.
timeout /t 5 >nul
