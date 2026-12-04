@echo off
REM Salva uma copia completa do banco em backup\banco_AAAAMMDD_HHMM.dump
cd /d "%~dp0"
if not exist backup mkdir backup
for /f %%t in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmm"') do set "TS=%%t"
docker compose up -d db >nul
docker compose exec -T db sh -c "pg_dump -U $POSTGRES_USER -d $POSTGRES_DB -Fc -f /backup/banco_%TS%.dump"
if errorlevel 1 (
  echo Falhou. O Docker esta aberto? Rode iniciar_crm.bat antes.
  pause & exit /b 1
)
if not exist "backup\banco_%TS%.dump" (
  echo O arquivo nao apareceu em backup\. Envie esta tela para analise.
  pause & exit /b 1
)
for %%f in ("backup\banco_%TS%.dump") do echo Backup salvo: %%~ff  (%%~zf bytes)
echo Para levar a outra maquina: copie a pasta inteira do projeto, incluindo .env e backup\.
pause
