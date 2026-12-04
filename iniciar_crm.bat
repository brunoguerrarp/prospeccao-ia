@echo off
REM Sobe banco, CRM e agendador no Docker e abre o CRM no navegador.
cd /d "%~dp0"
if not exist .env (
  echo Falta o arquivo .env nesta pasta. Copie o .env.example para .env e preencha a chave e a senha.
  pause & exit /b 1
)
docker info >nul 2>&1
if errorlevel 1 (
  echo Abrindo o Docker Desktop...
  start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
  for /l %%i in (1,1,60) do (
    timeout /t 3 /nobreak >nul
    docker info >nul 2>&1 && goto docker_ok
  )
  echo O Docker Desktop nao respondeu. Abra-o manualmente e rode este arquivo de novo.
  pause & exit /b 1
)
:docker_ok
if not exist backup mkdir backup
if not exist saida mkdir saida
echo Subindo banco, CRM e agendador. Na primeira vez demora alguns minutos...
docker compose up -d --build
if errorlevel 1 (
  echo.
  echo Falhou ao subir os containers. Copie a mensagem acima e envie para analise.
  pause & exit /b 1
)
set "PORTA=8000"
for /f "tokens=1,* delims==" %%a in ('findstr /b /c:"CRM_PORTA=" .env 2^>nul') do set "PORTA=%%b"
echo Aguardando o CRM responder...
for /l %%i in (1,1,45) do (
  powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing http://127.0.0.1:%PORTA%/ -TimeoutSec 3; exit 0 } catch { exit 1 }" >nul 2>&1 && goto crm_ok
  timeout /t 2 /nobreak >nul
)
echo O CRM nao respondeu. Rode ver_logs.bat e envie o que aparecer.
pause & exit /b 1
:crm_ok
start "" http://127.0.0.1:%PORTA%
echo.
echo CRM aberto em http://127.0.0.1:%PORTA%
echo Pode fechar esta janela: os containers continuam rodando em segundo plano.
timeout /t 6 >nul
