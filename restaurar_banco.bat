@echo off
REM Substitui o banco atual pelos dados de um backup.
REM Uso: restaurar_banco.bat                 (usa o backup mais recente da pasta backup\)
REM      restaurar_banco.bat caminho\arq.dump
cd /d "%~dp0"
if not exist backup mkdir backup
set "ARQ=%~1"
if "%ARQ%"=="" (
  for /f "delims=" %%f in ('dir /b /o-d backup\*.dump 2^>nul') do (
    set "ARQ=backup\%%f"
    goto achou
  )
  echo Nenhum .dump encontrado em backup\.
  pause & exit /b 1
)
:achou
if not exist "%ARQ%" (
  echo Arquivo nao encontrado: %ARQ%
  pause & exit /b 1
)
for %%f in ("%ARQ%") do set "NOME=%%~nxf"
if not exist "backup\%NOME%" copy "%ARQ%" "backup\%NOME%" >nul
echo.
echo ATENCAO: o banco atual sera SUBSTITUIDO pelos dados de %NOME%.
choice /m "Continuar"
if errorlevel 2 exit /b 0
docker compose up -d db
echo Aguardando o banco...
for /l %%i in (1,1,30) do (
  docker compose exec -T db sh -c "pg_isready -U $POSTGRES_USER -d $POSTGRES_DB" >nul 2>&1 && goto banco_ok
  timeout /t 2 /nobreak >nul
)
echo O banco nao respondeu.
pause & exit /b 1
:banco_ok
docker compose stop app agendador >nul 2>&1
docker compose exec -T db sh -c "pg_restore -U $POSTGRES_USER -d $POSTGRES_DB --clean --if-exists --no-owner /backup/%NOME%"
echo.
echo Restauracao concluida (avisos sobre objetos inexistentes sao normais).
docker compose up -d
echo CRM e agendador de volta. Abra com iniciar_crm.bat.
pause
