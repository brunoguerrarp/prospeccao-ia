#!/usr/bin/env python3
"""
Agendador da prospecção (roda no container 'agendador'; substitui o Agendador de Tarefas do Windows).

Configure no .env (opcional):
  AGENDA_ATIVA=1                     0 desliga
  AGENDA_HORARIOS=02:00              um ou mais, separados por vírgula (ex.: 02:00,13:00)
  AGENDA_DIAS=seg,ter,qua,qui,sex    dias da semana (seg..dom) ou "todos"
  AGENDA_COMANDO=tudo --limite 10    o que rodar (mesmos argumentos do pipeline.py)

O registro vai para saida/pipeline.log. Se o CRM estiver rodando um lote na hora, a rodada é pulada.
"""
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
DIAS = ["seg", "ter", "qua", "qui", "sex", "sab", "dom"]


def cfg():
    load_dotenv(BASE / ".env", override=True)          # relê a cada ciclo: mudou o .env, vale na próxima
    horarios = []
    for h in (os.getenv("AGENDA_HORARIOS") or "02:00").split(","):
        try:
            hh, mm = h.strip().split(":")
            horarios.append((int(hh), int(mm)))
        except ValueError:
            pass
    dias_txt = (os.getenv("AGENDA_DIAS") or "todos").lower().replace("á", "a")
    dias = set(range(7)) if dias_txt.strip() == "todos" else {DIAS.index(d.strip()[:3]) for d in dias_txt.split(",")
                                                               if d.strip()[:3] in DIAS}
    return {"ativa": (os.getenv("AGENDA_ATIVA") or "1") != "0", "horarios": sorted(horarios) or [(2, 0)],
            "dias": dias or set(range(7)), "comando": os.getenv("AGENDA_COMANDO") or "tudo --limite 10"}


def proxima(c, agora):
    for dia in range(8):
        d = agora.date() + timedelta(days=dia)
        if d.weekday() not in c["dias"]:
            continue
        for hh, mm in c["horarios"]:
            t = datetime(d.year, d.month, d.day, hh, mm)
            if t > agora:
                return t
    return agora + timedelta(days=1)


def rodar(comando):
    (BASE / "saida").mkdir(exist_ok=True)
    with open(BASE / "saida" / "pipeline.log", "a", encoding="utf-8") as logf:
        logf.write(f"\n===== agendador {datetime.now():%d/%m/%Y %H:%M} : pipeline {comando}\n"); logf.flush()
        r = subprocess.run([sys.executable, "-u", "pipeline.py", *shlex.split(comando)], cwd=BASE,
                           stdout=logf, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        logf.write(f"===== fim (código {r.returncode})\n")


def main():
    print("Agendador de prospecção iniciado.", flush=True)
    avisado = None
    while True:
        c = cfg()
        agora = datetime.now()
        if not c["ativa"]:
            if avisado != "off": print("Agenda desligada (AGENDA_ATIVA=0).", flush=True); avisado = "off"
            time.sleep(300); continue
        alvo = proxima(c, agora)
        chave = (alvo, c["comando"])
        if avisado != chave:
            print(f"Próxima rodada: {alvo:%a %d/%m %H:%M} → pipeline {c['comando']}", flush=True); avisado = chave
        espera = (alvo - agora).total_seconds()
        if espera > 60:
            time.sleep(min(espera - 30, 300)); continue    # acorda a cada 5 min para reler o .env
        time.sleep(max(espera, 0))
        print(f"{datetime.now():%d/%m %H:%M} rodando pipeline {c['comando']}", flush=True)
        try:
            rodar(c["comando"])
        except Exception as e:
            print(f"erro ao rodar: {e}", flush=True)
        time.sleep(61)


if __name__ == "__main__":
    main()
