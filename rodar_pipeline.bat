@echo off
REM Roda uma rodada do pipeline agora, dentro do container (a rotina diaria fica com o agendador).
cd /d "%~dp0"
if not exist saida mkdir saida
docker compose exec -T app python pipeline.py tudo --limite 10 >> saida\pipeline.log 2>&1
echo Rodada concluida. Veja saida\pipeline.log
timeout /t 5 >nul
