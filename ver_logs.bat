@echo off
REM Mostra o que o CRM e o agendador estao fazendo (Ctrl+C para sair).
cd /d "%~dp0"
docker compose ps
echo.
docker compose logs --tail 80 -f app agendador
