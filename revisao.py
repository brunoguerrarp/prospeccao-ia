#!/usr/bin/env python3
"""
Fila de revisão dos rascunhos.

  python revisao.py              # revisa um por um: [a]provar [e]ditar [d]escartar [p]ular [s]air
  python revisao.py --exportar   # gera um .eml por e-mail aprovado em saida\\envio (abre no Outlook pronto para enviar)
  python revisao.py --enviados   # marca como enviados os aprovados que você já mandou
  python revisao.py --resumo     # contagem por status
"""
import argparse
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate

import agente_prospeccao as ag

SQL_FILA = """
SELECT m.id, e.nome, e.cidade, e.nicho, e.prioridade, e.aderencia, e.motivo, e.site, c.email, c.nome,
       m.assunto, m.corpo
FROM mensagens m JOIN contatos c ON c.id = m.contato_id JOIN empresas e ON e.id = c.empresa_id
WHERE m.status = 'rascunho' AND c.opt_out = false
ORDER BY CASE e.prioridade WHEN 'A' THEN 0 WHEN 'B' THEN 1 ELSE 2 END, m.criado_em
"""


def editar_texto(texto):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
        fh.write(texto); caminho = fh.name
    if os.name == "nt":
        subprocess.call(["notepad.exe", caminho])          # espera você fechar o Bloco de Notas
    else:
        subprocess.call([os.environ.get("EDITOR", "nano"), caminho])
    with open(caminho, encoding="utf-8") as fh:
        novo = fh.read()
    os.remove(caminho)
    return novo.strip()


def revisar():
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute(SQL_FILA); fila = cur.fetchall()
    if not fila:
        print("Nenhum rascunho na fila."); return
    print(f"{len(fila)} rascunho(s) na fila.\n")
    for i, (mid, emp, cid, nicho, prio, ader, motivo, site, email, cnome, assunto, corpo) in enumerate(fila, 1):
        while True:
            print("=" * 72)
            print(f"[{i}/{len(fila)}] {emp} · {cid or '-'} · {nicho or '-'} · prioridade {prio or '-'} · aderência {ader if ader is not None else '-'}")
            print(f"Para: {email} ({cnome})   Site: {site or '-'}")
            if motivo: print(f"Nota: {motivo}")
            print("-" * 72)
            print(f"Assunto: {assunto}\n\n{corpo}")
            print("-" * 72)
            op = input("[a]provar  [e]ditar  [d]escartar  [p]ular  [s]air > ").strip().lower()[:1]
            if op == "e":
                texto = editar_texto(f"Assunto: {assunto}\n\n{corpo}")
                if texto.lower().startswith("assunto:"):
                    primeira, _, resto = texto.partition("\n")
                    assunto, corpo = primeira.split(":", 1)[1].strip(), resto.strip()
                else:
                    corpo = texto
                with ag.conectar() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE mensagens SET assunto = %s, corpo = %s WHERE id = %s", (assunto, corpo, mid))
                continue
            if op in ("a", "d"):
                with ag.conectar() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE mensagens SET status = %s WHERE id = %s",
                                ("aprovado" if op == "a" else "descartado", mid))
                print("aprovado" if op == "a" else "descartado")
            if op == "s":
                return
            break


def exportar():
    pasta = ag.BASE / "saida" / "envio" / datetime.now().strftime("%Y%m%d-%H%M")
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("""SELECT m.id, e.nome, c.email, m.assunto, m.corpo FROM mensagens m
                       JOIN contatos c ON c.id = m.contato_id JOIN empresas e ON e.id = c.empresa_id
                       WHERE m.status = 'aprovado' AND c.opt_out = false ORDER BY m.id""")
        aprovados = cur.fetchall()
    if not aprovados:
        print("Nenhum e-mail aprovado para exportar."); return
    pasta.mkdir(parents=True, exist_ok=True)
    for mid, emp, email, assunto, corpo in aprovados:
        msg = EmailMessage()
        msg["To"] = email; msg["Subject"] = assunto; msg["Date"] = formatdate(localtime=True)
        msg["X-Unsent"] = "1"                      # Outlook abre como rascunho pronto para enviar
        msg.set_content(corpo)
        (pasta / f"{mid:05d}-{ag.slug(emp)}.eml").write_bytes(bytes(msg))
    print(f"{len(aprovados)} e-mail(s) exportado(s) em {pasta}")
    print("Abra cada .eml (duplo clique), confira e envie. Depois rode: python revisao.py --enviados")


def marcar_enviados():
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM mensagens WHERE status = 'aprovado'")
        n = cur.fetchone()[0]
        if not n:
            print("Nenhum aprovado pendente."); return
        if input(f"Marcar {n} aprovado(s) como ENVIADO(s)? [s/N] ").strip().lower() != "s":
            return
        cur.execute("UPDATE mensagens SET status = 'enviado', enviado_em = now() WHERE status = 'aprovado'")
    print(f"{n} marcado(s) como enviado(s).")


def resumo():
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT status, count(*) FROM mensagens GROUP BY 1 ORDER BY 1")
        for s, n in cur.fetchall(): print(f"{s:12} {n}")


if __name__ == "__main__":
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group()
    g.add_argument("--exportar", action="store_true")
    g.add_argument("--enviados", action="store_true")
    g.add_argument("--resumo", action="store_true")
    a = p.parse_args()
    if a.exportar: exportar()
    elif a.enviados: marcar_enviados()
    elif a.resumo: resumo()
    else: revisar()
