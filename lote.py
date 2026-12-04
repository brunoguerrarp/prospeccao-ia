#!/usr/bin/env python3
"""
Modo lote: processa uma planilha CSV de empresas-alvo com o agente de prospecção.

  python lote.py empresas.csv              # grava no banco
  python lote.py empresas.csv --sem-banco  # só arquivos em saida\\
  python lote.py empresas.csv --limite 3   # processa só as 3 primeiras pendentes

Colunas do CSV (separador ; ou ,): empresa, site, nicho, cidade, destinatario,
contato_nome, contato_cargo, contato_email, origem
Só "empresa" e "site" são obrigatórias. Linhas sem site são puladas.
Empresas que já têm resumo no banco são puladas, a não ser que use --refazer.
"""
import argparse
import csv
import sys
import time
from datetime import datetime

import agente_prospeccao as ag

COLUNAS = ["empresa", "site", "nicho", "cidade", "destinatario", "contato_nome",
           "contato_cargo", "contato_email", "origem"]


def ler_csv(caminho):
    with open(caminho, encoding="utf-8-sig", newline="") as fh:
        amostra = fh.read(4096); fh.seek(0)
        sep = ";" if amostra.count(";") > amostra.count(",") else ","
        linhas = []
        for row in csv.DictReader(fh, delimiter=sep):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            if row.get("empresa"):
                linhas.append(row)
        return linhas


def ja_pesquisadas():
    try:
        with ag.conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT lower(nome) FROM empresas WHERE resumo_ia IS NOT NULL")
            return {r[0] for r in cur.fetchall()}
    except Exception as e:
        print(f"aviso: não consegui consultar o banco ({e}); nada será pulado por já existir.")
        return set()


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    p = argparse.ArgumentParser(description="Processa uma lista de empresas.")
    p.add_argument("csv")
    p.add_argument("--sem-banco", action="store_true")
    p.add_argument("--refazer", action="store_true", help="Processa de novo empresas já pesquisadas")
    p.add_argument("--limite", type=int, default=0, help="Máximo de empresas nesta rodada (0 = todas)")
    p.add_argument("--pausa", type=float, default=2.0, help="Segundos entre empresas")
    p.add_argument("--reescritas", type=int, default=2)
    a = p.parse_args()

    linhas = ler_csv(a.csv)
    contexto = ag.carregar_contexto()
    feitas = set() if (a.sem_banco or a.refazer) else ja_pesquisadas()
    padrao = ag.novo_parser().parse_args(["--empresa", "x"])

    relatorio, processadas = [], 0
    tokens_in = tokens_out = 0
    for i, row in enumerate(linhas, 1):
        nome = row["empresa"]
        def anota(status, detalhe="", **extra):
            relatorio.append({"empresa": nome, "status": status, "detalhe": detalhe, **extra})
            print(f"  -> {status}{': ' + detalhe if detalhe else ''}")

        print(f"\n[{i}/{len(linhas)}] {nome}")
        if not row.get("site"):
            anota("pulada", "sem site na planilha"); continue
        if nome.lower() in feitas:
            anota("pulada", "já pesquisada (use --refazer)"); continue
        if row.get("contato_nome") and not row.get("origem"):
            anota("pulada", "contato sem origem (LGPD)"); continue
        if a.limite and processadas >= a.limite:
            anota("pulada", "limite da rodada"); continue

        args = ag.argparse.Namespace(**vars(padrao))
        args.empresa = nome; args.sem_banco = a.sem_banco; args.reescritas = a.reescritas
        for c in COLUNAS[1:]:
            if row.get(c): setattr(args, c, row[c])
        try:
            r = ag.processar(args, contexto, log=lambda m: print("   " + m))
        except Exception as e:
            anota("erro", str(e)[:200]); processadas += 1; continue
        res = r["res"]; processadas += 1
        if r["uso"]:
            tokens_in += r["uso"].prompt_tokens; tokens_out += r["uso"].completion_tokens
        status = "aprovado" if not res["verificacao"] else "revisar"
        anota(status, "; ".join(res["verificacao"]), tentativas=res["tentativas"], confianca=res["confianca"],
              paginas=r["paginas"], assunto=res["assunto"], arquivo=str(r["arquivo"]))
        time.sleep(a.pausa)

    ag.BASE.joinpath("saida").mkdir(exist_ok=True)
    rel = ag.BASE / "saida" / f"lote-{datetime.now():%Y%m%d-%H%M}.csv"
    campos = ["empresa", "status", "confianca", "tentativas", "paginas", "assunto", "detalhe", "arquivo"]
    with open(rel, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader(); w.writerows(relatorio)

    cont = {}
    for r in relatorio: cont[r["status"]] = cont.get(r["status"], 0) + 1
    print("\n" + "=" * 70)
    print("Resumo: " + ", ".join(f"{v} {k}" for k, v in sorted(cont.items())))
    print(f"Tokens: {tokens_in} entrada / {tokens_out} saída")
    print(f"Relatório: {rel}")


if __name__ == "__main__":
    main()
