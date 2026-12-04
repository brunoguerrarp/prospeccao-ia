@echo off
REM Para banco, CRM e agendador (os dados ficam guardados).
cd /d "%~dp0"
docker compose stop
echo Parado. Para subir de novo: iniciar_crm.bat
timeout /t 4 >nul
