#!/usr/bin/env python3
"""
Fluxo automático de prospecção.

  python pipeline.py descobrir             # busca empresas novas por CNAE/cidade (rodar ~1x por semana)
  python pipeline.py enriquecer --limite 200 # só cadastro, grátis: descarta as pequenas
  python pipeline.py processar --limite 10 # pesquisa as maiores qualificadas: site, decisão e rascunho
  python pipeline.py tudo --limite 10      # descobre só se a fila estiver curta, depois processa
  python pipeline.py descobrir --cnae 2451200 --cidade "Caxias do Sul,Farroupilha"   # com filtros
  python pipeline.py descobrir --nicho Fundição --uf SC --cidade Joinville
  python pipeline.py contatos --limite 20  # acha site, telefone, WhatsApp e e-mail (Compras primeiro)
  python pipeline.py status                # resumo do funil

Nada é enviado. Os rascunhos ficam na fila: python revisao.py
"""
import argparse
import os
import sys
import time
from datetime import datetime

import agente_prospeccao as ag
import contatos as ct
import descoberta as dc

BASE = ag.BASE


def log(m): print(m, flush=True)


MIGRACOES = [
    """-- Fluxo automático de prospecção. Seguro para rodar mais de uma vez.
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS razao_social    TEXT,
    ADD COLUMN IF NOT EXISTS cnae            TEXT,
    ADD COLUMN IF NOT EXISTS porte           TEXT,
    ADD COLUMN IF NOT EXISTS capital_social  NUMERIC,
    ADD COLUMN IF NOT EXISTS email_inst      TEXT,
    ADD COLUMN IF NOT EXISTS email_origem    TEXT,
    ADD COLUMN IF NOT EXISTS telefone        TEXT,
    ADD COLUMN IF NOT EXISTS fonte           TEXT,
    ADD COLUMN IF NOT EXISTS site_confirmado BOOLEAN NOT NULL DEFAULT false,
    -- descoberta -> enriquecida -> pesquisada | descartada
    ADD COLUMN IF NOT EXISTS etapa           TEXT NOT NULL DEFAULT 'manual',
    ADD COLUMN IF NOT EXISTS decisao         TEXT,      -- prospectar | revisar | descartar
    ADD COLUMN IF NOT EXISTS motivo          TEXT,
    ADD COLUMN IF NOT EXISTS prioridade      TEXT,      -- A | B
    ADD COLUMN IF NOT EXISTS aderencia       INT;

CREATE INDEX IF NOT EXISTS empresas_etapa_idx ON empresas (etapa);
CREATE INDEX IF NOT EXISTS mensagens_status_idx ON mensagens (status);""",
    """-- Dados do cadastro guardados para a etapa de pesquisa. Seguro para rodar mais de uma vez.
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS email_receita TEXT,
    ADD COLUMN IF NOT EXISTS situacao      TEXT,
    ADD COLUMN IF NOT EXISTS uf            TEXT;

CREATE INDEX IF NOT EXISTS empresas_capital_idx ON empresas (capital_social DESC NULLS LAST);""",
    """-- Contatos achados no site e na web. Seguro para rodar mais de uma vez.
ALTER TABLE empresas
    ADD COLUMN IF NOT EXISTS telefones      TEXT,
    ADD COLUMN IF NOT EXISTS whatsapp       TEXT,
    ADD COLUMN IF NOT EXISTS emails_site    TEXT,
    ADD COLUMN IF NOT EXISTS email_compras  TEXT,
    ADD COLUMN IF NOT EXISTS contatos_em    TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS contatos_fonte TEXT;""",
    """-- Abordagens fora do e-mail (ligação, WhatsApp, LinkedIn) e o resultado de cada uma.
CREATE TABLE IF NOT EXISTS abordagens (
    id           SERIAL PRIMARY KEY,
    empresa_id   INT NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    contato_id   INT REFERENCES contatos(id) ON DELETE SET NULL,
    canal        TEXT NOT NULL,
    destino      TEXT,
    texto        TEXT NOT NULL,
    texto2       TEXT,
    observacao   TEXT,
    nota         TEXT,
    status       TEXT NOT NULL DEFAULT 'modelo'
                 CHECK (status IN ('modelo', 'feita', 'respondeu', 'sem_resposta', 'descartada')),
    criado_em    TIMESTAMPTZ NOT NULL DEFAULT now(),
    feito_em     TIMESTAMPTZ,
    resultado_em TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS abordagens_empresa_idx ON abordagens (empresa_id);""",
]


def garantir_banco():
    """Aplica as migrações (idempotentes) antes de qualquer comando. Não depende de arquivos .sql."""
    with ag.conectar() as conn, conn.cursor() as cur:
        for sql in MIGRACOES:
            cur.execute(sql)
        pasta = ag.BASE / "db" / "migrations"          # migrações extras, se existirem
        for arq in sorted(pasta.glob("*.sql")) if pasta.exists() else []:
            if not arq.name.startswith(("02_", "03_", "04_", "05_")):
                cur.execute(arq.read_text(encoding="utf-8"))


def gravar_descobertas(achadas):
    novas = 0
    with ag.conectar() as conn, conn.cursor() as cur:
        for e in achadas:
            nome = dc.nome_curto(e) or e["cnpj"]
            cur.execute("SELECT 1 FROM empresas WHERE cnpj = %s OR lower(nome) = lower(%s)", (e["cnpj"], nome))
            if cur.fetchone():
                continue
            cur.execute("""INSERT INTO empresas (nome, razao_social, cnpj, cnae, nicho, cidade, fonte, etapa)
                           VALUES (%s, %s, %s, %s, %s, %s, 'casadosdados', 'descoberta')""",
                        (nome, e["razao_social"], e["cnpj"], e["cnae"], e["nicho"], (e["municipio"] or "").title()))
            novas += 1
    return novas


def cmd_descobrir(config, debug=False):
    filtro = f"{sum(len(v) for v in config['nichos'].values())} CNAE(s)"
    if config.get("so_cidades"):
        filtro += f", cidades: {', '.join(config['cidades'])}"
    log(f"Descobrindo empresas em {config['uf']} ({filtro}) ...")
    total = {"achadas": 0, "novas": 0}

    def ao_terminar_cnae(lista):
        n = gravar_descobertas(lista)
        total["achadas"] += len(lista); total["novas"] += n
        log(f"    gravadas: {n} nova(s)")

    dc.descobrir(config, log=log, debug=debug, ao_terminar_cnae=ao_terminar_cnae)
    log(f"{total['achadas']} encontradas, {total['novas']} novas na fila.")
    return total["novas"]


def decidir(res, emp, config):
    ader, fab = res.get("aderencia", 0), res.get("fabricacao_propria", False)
    if not fab:
        return "descartar", None, "site não indica fabricação própria"
    if ader < config["aderencia_descarte"]:
        return "descartar", None, f"aderência {ader}: {res.get('motivo_aderencia', '')}"
    if ader < config["aderencia_minima"]:
        return "revisar", "B", f"aderência incerta ({ader}): {res.get('motivo_aderencia', '')}"
    prio = "A" if (emp.get("capital_social") or 0) >= config["capital_prioridade_a"] or ader >= 80 else "B"
    return "prospectar", prio, f"aderência {ader}: {res.get('motivo_aderencia', '')}"


def atualizar(cur, emp_id, **campos):
    sets = ", ".join(f"{k} = %s" for k in campos) + ", atualizado_em = now()"
    cur.execute(f"UPDATE empresas SET {sets} WHERE id = %s", (*campos.values(), emp_id))


def enriquecer_uma(emp_id, config):
    """Só cadastro (grátis, sem modelo). Descarta as que não passam nas regras objetivas."""
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT nome, razao_social, cnpj, cidade FROM empresas WHERE id = %s", (emp_id,))
        nome, razao, cnpj, cidade = cur.fetchone()
    d = dc.enriquecer(cnpj)
    if not d:
        with ag.conectar() as conn, conn.cursor() as cur:
            atualizar(cur, emp_id, etapa="enriquecida", motivo="cadastro indisponível na API")
        return "sem dados"
    emp = {"cnpj": cnpj, "razao_social": d["razao_social"] or razao, "nome_fantasia": d["nome_fantasia"] or nome,
           "capital_social": d["capital_social"], "porte": d["porte"], "situacao": d["situacao"]}
    ok, motivo = dc.qualificar_cadastro(emp, config)
    with ag.conectar() as conn, conn.cursor() as cur:
        atualizar(cur, emp_id, capital_social=d["capital_social"] or None, porte=d["porte"], situacao=d["situacao"],
                  telefone=d["telefone"], email_receita=d["email"], uf=d["uf"], cidade=(d["municipio"] or cidade or "").title(),
                  razao_social=d["razao_social"] or razao,
                  etapa="enriquecida" if ok else "descartada",
                  **({} if ok else {"decisao": "descartar", "motivo": motivo}))
    return "qualificada" if ok else "descartada"


def _dados_empresa(emp_id):
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("""SELECT nome, razao_social, cnpj, nicho, cidade, uf, email_receita, capital_social,
                              site, site_confirmado, etapa, decisao, motivo
                       FROM empresas WHERE id = %s""", (emp_id,))
        r = cur.fetchone()
    k = ("nome", "razao_social", "cnpj", "nicho", "cidade", "uf", "email_receita", "capital_social",
         "site", "site_confirmado", "etapa", "decisao", "motivo")
    d = dict(zip(k, r))
    d["emp"] = {"cnpj": d["cnpj"], "razao_social": d["razao_social"], "nome_fantasia": d["nome"],
                "municipio": d["cidade"], "uf": d["uf"], "email": d["email_receita"],
                "capital_social": float(d["capital_social"] or 0)}
    return d


def buscar_contatos_uma(emp_id, usar_web=True, modelo=None, d=None):
    """Acha o site (se faltar) e coleta telefones, WhatsApp e e-mails, com prioridade para Compras.
    Grava na empresa e devolve (site, html, via, nivel, info)."""
    d = d or _dados_empresa(emp_id)
    site = html = via = None; nivel = 0; dados_web, paginas_web = {}, []
    if d["site"]:
        try:
            site, html, via = d["site"], ag.baixar(d["site"]), "informado"
            nivel = 2 if d["site_confirmado"] else max(1, ct.nivel_site(html, d["emp"], site))
        except Exception as e:
            log(f"   não consegui abrir {d['site']} ({str(e)[:80]}); procurando outro")
            site = None
    if not site:
        site, html, via, nivel, dados_web, paginas_web = ct.achar_site(d["emp"], modelo, usar_web, log)
    if not site:
        with ag.conectar() as conn, conn.cursor() as cur:
            atualizar(cur, emp_id, contatos_em=datetime.now(),
                      contatos_fonte="não consegui abrir o site cadastrado" if d["site"] else "site não encontrado")
        return None, None, None, 0, None
    info = ct.coletar_contatos(site, html, dados_web, paginas_web, log)
    todos = sorted({e for lst in info["emails"].values() for e in lst})
    fonte = f"{via}: " + ", ".join(info["paginas_lidas"][:4])
    with ag.conectar() as conn, conn.cursor() as cur:
        atualizar(cur, emp_id, site=site, site_confirmado=(nivel == 2),
                  telefones="; ".join(info["telefones"]) or None, whatsapp="; ".join(info["whatsapp"]) or None,
                  emails_site="; ".join(todos) or None, email_compras=info["email_compras"],
                  email_inst=info["email_preferido"],
                  email_origem=(f"publicado em {info['fonte'].get(info['email_preferido']) or site}"
                                if info["email_preferido"] else None),
                  contatos_em=datetime.now(), contatos_fonte=fonte[:500])
    log(f"   site: {site} (via {via}{'' if nivel == 2 else ', sem cidade/CNPJ na página'})")
    log(f"   contatos: {len(info['telefones'])} tel, {len(info['whatsapp'])} WhatsApp, {len(todos)} e-mail(s)"
        + (f" | COMPRAS: {info['email_compras']}" if info["email_compras"] else ""))
    return site, html, via, nivel, info


def pesquisar_uma(emp_id, config, contexto, usar_web=True, modelo=None):
    d = _dados_empresa(emp_id)
    nome, nicho, cidade, emp = d["nome"], d["nicho"], d["cidade"], d["emp"]
    cap_txt = f"R$ {emp['capital_social']:,.0f}".replace(",", ".") if emp["capital_social"] else "capital n/i"
    log(f"\n== {nome} ({cap_txt})")

    site, html, via, nivel, info = buscar_contatos_uma(emp_id, usar_web, modelo, d)
    if not site:
        with ag.conectar() as conn, conn.cursor() as cur:
            atualizar(cur, emp_id, etapa="pesquisada", decisao="revisar", motivo="site oficial não encontrado")
        log("   revisar: site não encontrado"); return "revisar"

    email, compras = info["email_preferido"], info["email_compras"]
    args = ag.novo_parser().parse_args(["--empresa", nome])
    args.site, args.nicho, args.cidade = site, nicho, cidade
    if compras:
        args.destinatario = "Compras / Suprimentos"
    if modelo: args.modelo = modelo
    r = ag.processar(args, contexto, log=lambda m: log("   " + m))
    res = r["res"]

    decisao, prio, motivo = decidir(res, emp, config)
    if decisao == "prospectar" and nivel < 2:
        decisao, motivo = "revisar", "confira se o site é desta empresa (página não cita cidade nem CNPJ); " + motivo
    if decisao == "prospectar" and not email:
        decisao, motivo = "revisar", "sem e-mail publicado no site; " + motivo
    if decisao == "prospectar" and res["verificacao"]:
        decisao, motivo = "revisar", "rascunho reprovado na verificação: " + "; ".join(res["verificacao"])
    if prio == "A":
        motivo += " | PRIORIDADE A: vale buscar o decisor e trocar o destinatário"
    with ag.conectar() as conn, conn.cursor() as cur:
        atualizar(cur, emp_id, etapa="pesquisada", decisao=decisao, prioridade=prio, aderencia=res["aderencia"],
                  motivo=motivo[:900])
        if decisao != "descartar" and email:
            contato_id = None
            outro = next((e for g in ("comercial", "geral", "engenharia", "outro")
                          for e in info["emails"].get(g, []) if e != compras), None)
            for em, rotulo, cargo in ((compras, "Compras", "Compras / Suprimentos"),
                                      (outro, "Contato institucional", "Comercial / Geral" if compras else args.destinatario)):
                if not em: continue
                cur.execute("SELECT id FROM contatos WHERE empresa_id = %s AND lower(email) = lower(%s)", (emp_id, em))
                row = cur.fetchone()
                if row:
                    cid = row[0]
                else:
                    cur.execute("""INSERT INTO contatos (empresa_id, nome, cargo, email, origem_dado)
                                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                                (emp_id, rotulo, cargo, em, f"publicado em {info['fonte'].get(em) or site}"))
                    cid = cur.fetchone()[0]
                if em == email: contato_id = cid
            cur.execute("""INSERT INTO mensagens (contato_id, canal, assunto, corpo, status, modelo_ia)
                           VALUES (%s, 'email', %s, %s, 'rascunho', %s)""",
                        (contato_id, res["assunto"], res["corpo"], args.modelo))
    log(f"   decisão: {decisao}{' (' + prio + ')' if prio else ''} — {motivo[:140]}")
    return decisao


def cmd_contatos(limite, usar_web, modelo, emp_id=None):
    """Completa site e contatos de quem está sem. Se achar site de quem ficou em 'revisar: site não
    encontrado', devolve a empresa para a fila de pesquisa."""
    with ag.conectar() as conn, conn.cursor() as cur:
        if emp_id:
            ids = [emp_id]
        else:
            cur.execute("""SELECT id FROM empresas
                           WHERE etapa IN ('enriquecida', 'pesquisada') AND coalesce(decisao, '') <> 'descartar'
                             AND contatos_em IS NULL
                             AND (site IS NULL OR (telefones IS NULL AND email_inst IS NULL))
                           ORDER BY (porte ILIKE '%%DEMAIS%%') DESC, capital_social DESC NULLS LAST, id
                           LIMIT %s""", (limite,))
            ids = [r[0] for r in cur.fetchall()]
    if not ids:
        log("Nenhuma empresa sem contato pendente."); return {}
    log(f"Buscando site e contatos de {len(ids)} empresa(s) ...")
    cont = {}
    for n, i in enumerate(ids, 1):
        d = _dados_empresa(i)
        log(f"\n[{n}/{len(ids)}] {d['nome']}")
        try:
            site, _, _, _, info = buscar_contatos_uma(i, usar_web, modelo, d)
            if not site:
                k = "sem site"; log("   site não encontrado")
            else:
                k = "com compras" if info["email_compras"] else ("com contato" if (info["email_preferido"] or info["telefones"]) else "só site")
                if d["decisao"] == "revisar" and "site oficial não encontrado" in (d["motivo"] or ""):
                    with ag.conectar() as conn, conn.cursor() as cur:
                        atualizar(cur, i, etapa="enriquecida", decisao=None, motivo="site achado na busca de contatos")
                    log("   volta para a fila de pesquisa")
        except Exception as e:
            k = "erro"; log(f"   erro: {str(e)[:200]}")
        cont[k] = cont.get(k, 0) + 1
    log("\nContatos: " + ", ".join(f"{v} {k}" for k, v in cont.items()))
    return cont


def cmd_enriquecer(config, limite, pausa=0.7):
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM empresas WHERE etapa = 'descoberta' ORDER BY id LIMIT %s", (limite,))
        ids = [r[0] for r in cur.fetchall()]
    if not ids:
        log("Nada para enriquecer."); return {}
    log(f"Enriquecendo {len(ids)} empresa(s) pelo cadastro (sem custo de IA) ...")
    cont, ultimo_erro, seguidos = {}, None, 0
    for n, i in enumerate(ids, 1):
        t0 = time.time()
        print(f"   [{n}/{len(ids)}] ", end="", flush=True)
        try:
            k = enriquecer_uma(i, config); seguidos = 0
            print(f"{k} ({time.time() - t0:.1f}s)", flush=True)
        except Exception as e:
            k = "erro"; msg = str(e).splitlines()[0][:150]
            print(f"erro ({time.time() - t0:.1f}s)", flush=True)
            seguidos = seguidos + 1 if msg == ultimo_erro else 1; ultimo_erro = msg
            log(f"   erro: {msg}")
            if seguidos >= 5:
                cont["erro"] = cont.get("erro", 0) + 1
                log(f"PARADO: o mesmo erro se repetiu 5 vezes seguidas. Corrija a causa e rode de novo.\n  {msg}")
                break
        cont[k] = cont.get(k, 0) + 1
        if n % 25 == 0:
            log(f"   {n}/{len(ids)} — " + ", ".join(f"{v} {k}" for k, v in cont.items()))
        time.sleep(pausa)
    log("Enriquecimento: " + ", ".join(f"{v} {k}" for k, v in cont.items()))
    return cont


def cmd_processar(config, limite, usar_web, modelo):
    contexto = ag.carregar_contexto()
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM empresas WHERE etapa = 'enriquecida' AND decisao IS NULL")
        prontas = cur.fetchone()[0]
    if prontas < limite:
        cmd_enriquecer(config, max(100, limite * 10))
    with ag.conectar() as conn, conn.cursor() as cur:
        # maiores primeiro: porte DEMAIS, depois capital
        cur.execute("""SELECT id FROM empresas WHERE etapa = 'enriquecida' AND decisao IS NULL
                       ORDER BY (porte ILIKE '%%DEMAIS%%') DESC, capital_social DESC NULLS LAST, id
                       LIMIT %s""", (limite,))
        ids = [r[0] for r in cur.fetchall()]
    if not ids:
        log("Nenhuma empresa qualificada pendente. Rode: python pipeline.py descobrir"); return {}
    cont = {}
    for i in ids:
        try:
            k = pesquisar_uma(i, config, contexto, usar_web, modelo)
        except Exception as e:
            log(f"   erro: {str(e)[:200]}")
            with ag.conectar() as conn, conn.cursor() as cur:
                atualizar(cur, i, decisao="revisar", motivo=f"erro no processamento: {str(e)[:300]}")
            k = "erro"
        cont[k] = cont.get(k, 0) + 1
    log("\nRodada: " + ", ".join(f"{v} {k}" for k, v in cont.items()))
    return cont


def cmd_status():
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT etapa, coalesce(decisao, '-'), count(*) FROM empresas GROUP BY 1, 2 ORDER BY 1, 2")
        linhas = cur.fetchall()
        cur.execute("SELECT status, count(*) FROM mensagens GROUP BY 1 ORDER BY 1")
        msgs = cur.fetchall()
    log("Empresas por etapa/decisão:")
    for e, d, n in linhas: log(f"  {e:12} {d:11} {n}")
    log("Mensagens:")
    for s, n in msgs: log(f"  {s:12} {n}")


TRAVA = BASE / "saida" / "pipeline.lock"
COMANDOS_QUE_GRAVAM = {"descobrir", "enriquecer", "processar", "contatos", "tudo"}


def pegar_trava(comando):
    """Impede duas rodadas em lote ao mesmo tempo (ex.: agendador e CRM). Trava com mais de 6 h é ignorada."""
    TRAVA.parent.mkdir(exist_ok=True)
    try:
        if TRAVA.exists() and time.time() - TRAVA.stat().st_mtime > 6 * 3600:
            TRAVA.unlink()
        fd = os.open(TRAVA, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, f"{comando} {datetime.now():%d/%m %H:%M}".encode()); os.close(fd)
        return True
    except FileExistsError:
        try: info = TRAVA.read_text()
        except Exception: info = "?"
        log(f"Já há uma rodada em andamento ({info}). Tente de novo quando ela terminar.")
        return False


def soltar_trava():
    try: TRAVA.unlink()
    except FileNotFoundError: pass


def main():
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
    p = argparse.ArgumentParser()
    p.add_argument("comando", choices=["descobrir", "enriquecer", "processar", "pesquisar", "contatos", "tudo", "status"])
    p.add_argument("--limite", type=int, default=10)
    p.add_argument("--id", type=int, help="Empresa específica (comando pesquisar)")
    p.add_argument("--sem-web", action="store_true", help="Não usa busca paga na web para achar sites")
    p.add_argument("--modelo", default=None)
    p.add_argument("--debug", action="store_true", help="Salva a resposta bruta da Casa dos Dados")
    p.add_argument("--nicho", action="append", help="descobrir: só este nicho da config (pode repetir)")
    p.add_argument("--cnae", help="descobrir: CNAEs separados por vírgula, ex.: 2451200,2539001")
    p.add_argument("--cidade", help="descobrir: cidades separadas por vírgula, ex.: 'Caxias do Sul, Farroupilha'")
    p.add_argument("--uf", help="descobrir: UF (padrão: a da config)")
    p.add_argument("--rotulo", help="descobrir: nome do nicho para CNAEs que não estão na config")
    a = p.parse_args()
    config = dc.carregar_config()
    log(f"[{datetime.now():%d/%m/%Y %H:%M}] pipeline {a.comando}")
    garantir_banco()
    em_lote = a.comando in COMANDOS_QUE_GRAVAM and not a.id
    if em_lote and not pegar_trava(a.comando):
        sys.exit(2)
    try:
        executar(a, p, config)
    finally:
        if em_lote:
            soltar_trava()


def executar(a, p, config):
    if a.comando == "descobrir":
        lista = lambda t: [x.strip() for x in (t or "").split(",") if x.strip()]
        try:
            config = dc.filtrar(config, a.nicho, lista(a.cnae), lista(a.cidade), a.uf, a.rotulo)
        except ValueError as e:
            p.error(str(e))
        cmd_descobrir(config, a.debug)
    elif a.comando == "pesquisar":
        if not a.id:
            p.error("pesquisar precisa de --id")
        with ag.conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT etapa FROM empresas WHERE id = %s", (a.id,))
            row = cur.fetchone()
        if not row:
            log(f"Empresa {a.id} não existe."); return
        if row[0] == "descoberta":
            log(f"Cadastro: {enriquecer_uma(a.id, config)}")
        log("Pesquisa: " + pesquisar_uma(a.id, config, ag.carregar_contexto(), not a.sem_web, a.modelo))
    elif a.comando == "enriquecer":
        cmd_enriquecer(config, a.limite)
    elif a.comando == "contatos":
        cmd_contatos(a.limite, not a.sem_web, a.modelo, a.id)
    elif a.comando == "processar":
        cmd_processar(config, a.limite, not a.sem_web, a.modelo)
    elif a.comando == "tudo":
        with ag.conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM empresas WHERE etapa IN ('descoberta', 'enriquecida') AND decisao IS NULL")
            fila = cur.fetchone()[0]
        if fila < a.limite * 3:
            cmd_descobrir(config, a.debug)
        cmd_enriquecer(config, 200)
        cmd_processar(config, a.limite, not a.sem_web, a.modelo)
        cmd_status()
    else:
        cmd_status()


if __name__ == "__main__":
    main()
