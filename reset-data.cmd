@echo off
rem TicketGuard: deletes ALL the data (accounts, purchases, queues, metrics) and starts from zero.
rem The seeder creates the test accounts and the events again with dates relative to this start.
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title TicketGuard - reset data
choice /c YN /m "Every account, purchase and event will be deleted. Continue"
if errorlevel 2 exit /b 0
docker compose --env-file .env -f deploy\event\compose.yaml down -v
docker compose --env-file .env -f deploy\platform\compose.yaml down -v
call "%~dp0start.cmd"
