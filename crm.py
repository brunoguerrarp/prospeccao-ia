#!/usr/bin/env python3
"""
CRM de prospecção — painel local.
  python crm.py          -> abre http://127.0.0.1:8000 no navegador
Usa o mesmo banco, pipeline e agente da linha de comando. Só aceita conexões da própria máquina.
"""
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from collections import deque
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import abordagem as ab
import agente_prospeccao as ag
import descoberta as dc

BASE = ag.BASE
app = FastAPI(title="CRM Prospecção")
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/marca/logo.png", include_in_schema=False)
def logo():
    """Sua logo em marca/logo.png (fora do Git); sem ela, a logo genérica de static/."""
    from fastapi.responses import FileResponse
    propria = BASE / "marca" / "logo.png"
    return FileResponse(propria if propria.exists() else BASE / "static" / "logo.png")
tpl = Jinja2Templates(directory=BASE / "templates")

POR_PAGINA = 50
ETAPAS = ["descoberta", "enriquecida", "pesquisada", "descartada", "manual"]
DECISOES = ["prospectar", "revisar", "descartar"]


# ------------------------------------------------------------------ banco
def consulta(sql, params=(), um=False):
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        if cur.description is None:
            return None
        cols = [c.name for c in cur.description]
        linhas = [dict(zip(cols, r)) for r in cur.fetchall()]
    return (linhas[0] if linhas else None) if um else linhas


def executa(sql, params=()):
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute(sql, params)


def garantir_banco():
    import pipeline
    pipeline.garantir_banco()


def contagens():
    try:
        r = consulta("""SELECT
            (SELECT count(*) FROM mensagens WHERE status = 'rascunho') AS fila,
            (SELECT count(*) FROM mensagens WHERE status = 'aprovado') AS aprovados""", um=True)
        return r or {"fila": 0, "aprovados": 0}
    except Exception:
        return {"fila": "?", "aprovados": "?"}


# ------------------------------------------------------------------ formatação
def brl(v):
    if v in (None, ""): return "—"
    v = float(v)
    if v >= 1e6: return f"R$ {v / 1e6:.1f} mi".replace(".", ",")
    if v >= 1e3: return f"R$ {v / 1e3:.0f} mil"
    return f"R$ {v:.0f}"


def cnpj_fmt(c):
    c = re.sub(r"\D", "", c or "")
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if len(c) == 14 else (c or "—")


def fone(t):
    d = re.sub(r"\D", "", t or "")
    if len(d) == 10: return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    if len(d) == 11: return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    return t or "—"


def lista(txt):
    return [x.strip() for x in (txt or "").split(";") if x.strip()]


def so_num(t):
    d = re.sub(r"\D", "", t or "")
    return d if d.startswith("0800") else "55" + d


def quando(dt):
    if not dt: return "—"
    return dt.strftime("%d/%m %H:%M")


tpl.env.globals.update(marca=ag.empresa_nome, brl=brl, cnpj_fmt=cnpj_fmt, quando=quando, contagens=contagens, fone=fone, lista=lista, so_num=so_num)


def render(request, nome, **ctx):
    return tpl.TemplateResponse(request, nome, ctx)


# ------------------------------------------------------------------ executor do pipeline
class Tarefa:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.linhas = deque(maxlen=3000)
        self.titulo = ""
        self.inicio = None
        self.fim = None
        self.codigo = None

    @property
    def rodando(self):
        return self.proc is not None and self.proc.poll() is None

    def iniciar(self, titulo, args):
        with self.lock:
            if self.rodando:
                return False
            self.linhas.clear(); self.titulo = titulo; self.inicio = datetime.now(); self.fim = None; self.codigo = None
            env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
            self.proc = subprocess.Popen([sys.executable, "-u", "pipeline.py", *args], cwd=BASE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace", env=env,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            threading.Thread(target=self._ler, daemon=True).start()
            return True

    def _ler(self):
        for linha in self.proc.stdout:
            self.linhas.append(linha.rstrip("\n"))
        self.codigo = self.proc.wait()
        self.fim = datetime.now()

    def parar(self):
        if self.rodando:
            self.proc.terminate()
            self.linhas.append("— interrompido pelo usuário —")


TAREFA = Tarefa()
tpl.env.globals["tarefa"] = lambda: TAREFA


# ------------------------------------------------------------------ e-mail: verificação, saudação, reescrita
def contexto():
    return ag.carregar_contexto()


def verificar(corpo, empresa):
    try:
        return ag.verificar_email(corpo, empresa, contexto())
    except Exception as e:
        return [f"verificação indisponível: {e}"]


def saudacao_de(nome_contato):
    real = nome_contato and nome_contato.strip().lower() not in ("contato institucional", "")
    return f"Olá, {nome_contato.split()[0]}," if real else "Olá,"


def aplicar_saudacao(corpo, nome_contato):
    """Troca só a linha da saudação ('Olá,' ou 'Olá, Fulano,') pela do novo destinatário."""
    nova = saudacao_de(nome_contato)
    linhas = corpo.split("\n")
    if linhas and re.match(r"^\s*ol[áa]\b[^\n]{0,40},\s*$", linhas[0], re.I):
        linhas[0] = nova
        return "\n".join(linhas)
    return f"{nova}\n\n{corpo.lstrip()}"


def reescrever_ia(msg, instrucao):
    ctx = contexto()
    pedido = (f"## Contexto da {ag.empresa_nome()}\n{ctx}\n\n## Empresa-alvo\nNome: {msg['empresa']}\nNicho: {msg['nicho'] or '-'}\n"
              f"Cidade: {msg['cidade'] or '-'}\nDestinatário (área/cargo): {msg['cargo'] or 'Engenharia de Processos / Manufatura'}\n"
              f"Saudação: {msg['corpo'].splitlines()[0] if msg['corpo'] else 'Olá,'}\n\n"
              f"## O que já sabemos da empresa\n{msg['resumo_ia'] or '(sem resumo)'}\n\n"
              f"## Rascunho atual\nAssunto: {msg['assunto']}\n\n{msg['corpo']}\n\n"
              f"## Pedido de ajuste do usuário\n{instrucao or 'Melhore o texto mantendo as regras.'}\n\n"
              "Reescreva o e-mail atendendo ao pedido e seguindo TODAS as regras. Responda no mesmo formato JSON.")
    resposta, _ = ag.chamar_llm(ag.montar_sistema(ctx), pedido, os.getenv("LLM_MODEL") or ag.MODELO_PADRAO)
    dados = ag.json_resposta(resposta)
    corpo = ag.separar_saudacao((dados.get("corpo") or msg["corpo"]).strip(), saudacao_de(msg.get("contato")))
    return (dados.get("assunto") or msg["assunto"]).strip(), corpo


SQL_MSG = """
SELECT m.id, m.assunto, m.corpo, m.status, m.criado_em, m.enviado_em, m.contato_id,
       c.nome AS contato, c.email, c.cargo, c.opt_out,
       e.id AS empresa_id, e.nome AS empresa, e.nicho, e.cidade, e.prioridade, e.aderencia, e.motivo, e.site,
       e.resumo_ia, e.capital_social
FROM mensagens m JOIN contatos c ON c.id = m.contato_id JOIN empresas e ON e.id = c.empresa_id
"""


def mensagem(mid):
    m = consulta(SQL_MSG + " WHERE m.id = %s", (mid,), um=True)
    if m:
        m["verificacao"] = verificar(m["corpo"], m["empresa"])
        m["contatos"] = consulta("SELECT id, nome, email, cargo FROM contatos WHERE empresa_id = %s AND opt_out = false ORDER BY id",
                                 (m["empresa_id"],))
    return m


# ------------------------------------------------------------------ rotas: painel
@app.get("/", response_class=HTMLResponse)
def painel(request: Request):
    f = consulta("""SELECT
        count(*) AS total,
        count(*) FILTER (WHERE etapa = 'descoberta') AS descoberta,
        count(*) FILTER (WHERE etapa = 'enriquecida' AND decisao IS NULL) AS qualificadas,
        count(*) FILTER (WHERE etapa IN ('pesquisada', 'enriquecida') AND decisao IS NOT NULL) AS pesquisadas,
        count(*) FILTER (WHERE decisao = 'prospectar') AS prospectar,
        count(*) FILTER (WHERE decisao = 'revisar') AS revisar,
        count(*) FILTER (WHERE decisao = 'descartar') AS descartadas,
        count(*) FILTER (WHERE prioridade = 'A') AS prio_a
        FROM empresas""", um=True)
    m = consulta("""SELECT
        count(*) FILTER (WHERE status = 'rascunho') AS rascunho,
        count(*) FILTER (WHERE status = 'aprovado') AS aprovado,
        count(*) FILTER (WHERE status = 'enviado') AS enviado,
        count(*) FILTER (WHERE status = 'respondido') AS respondido,
        count(*) FILTER (WHERE status = 'descartado') AS descartado FROM mensagens""", um=True)
    nichos = consulta("""SELECT coalesce(nicho, '—') AS nicho, count(*) AS total,
        count(*) FILTER (WHERE etapa NOT IN ('descartada') AND coalesce(decisao, '') <> 'descartar') AS vivas,
        count(*) FILTER (WHERE decisao = 'prospectar') AS prospectar
        FROM empresas GROUP BY 1 ORDER BY total DESC""")
    canais = consulta("""SELECT 'E-mail' AS canal, count(*) FILTER (WHERE status IN ('enviado', 'respondido')) AS feitas,
            count(*) FILTER (WHERE status = 'respondido') AS respostas FROM mensagens
        UNION ALL
        SELECT CASE canal WHEN 'ligacao' THEN 'Ligação' WHEN 'whatsapp' THEN 'WhatsApp' ELSE 'LinkedIn' END,
            count(*) FILTER (WHERE status IN ('feita', 'respondeu', 'sem_resposta')),
            count(*) FILTER (WHERE status = 'respondeu') FROM abordagens GROUP BY canal""")
    recentes = consulta("""SELECT id, nome, nicho, cidade, decisao, prioridade, aderencia, atualizado_em FROM empresas
        WHERE decisao IN ('prospectar', 'revisar') ORDER BY atualizado_em DESC LIMIT 8""")
    funil = [("Descobertas", f["total"], "Encontradas na Casa dos Dados"),
             ("Qualificadas", f["total"] - f["descartadas"] - f["descoberta"], "Passaram no cadastro"),
             ("Pesquisadas", f["pesquisadas"], "Site lido e avaliado pela IA"),
             ("Prospectar", f["prospectar"], "Boas candidatas"),
             ("Enviadas", m["enviado"] + m["respondido"], "E-mails que saíram"),
             ("Responderam", m["respondido"], "Conversas abertas")]
    return render(request, "painel.html", f=f, m=m, funil=funil, topo=max(1, funil[0][1]), nichos=nichos,
                  recentes=recentes, canais=canais, pagina="painel")


# ------------------------------------------------------------------ rotas: executar
@app.get("/executar", response_class=HTMLResponse)
def executar(request: Request):
    cfg = dc.carregar_config()
    return render(request, "executar.html", t=TAREFA, pagina="executar", cfg=cfg)


# ------------------------------------------------------------------ IBGE: descrição do CNAE e lista de cidades
_CACHE_IBGE = {}


def _ibge(url):
    if url not in _CACHE_IBGE:
        import requests
        r = requests.get(url, timeout=8, headers={"Accept": "application/json"})
        r.raise_for_status()
        _CACHE_IBGE[url] = r.json()
    return _CACHE_IBGE[url]


@app.get("/ibge/cnae", response_class=HTMLResponse)
def ibge_cnae(cnae: str = ""):
    cfg = dc.carregar_config()
    dono = {c: n for n, lst in cfg["nichos"].items() for c in lst}
    partes = []
    for c in [x.strip() for x in cnae.split(",") if x.strip()][:10]:
        d = re.sub(r"\D", "", c)
        if len(d) != 7:
            partes.append(f'<span class="bad">{c}: use 7 dígitos</span>'); continue
        try:
            j = _ibge(f"https://servicodados.ibge.gov.br/api/v2/cnae/subclasses/{d}")
            j = j[0] if isinstance(j, list) and j else j
            desc = (j or {}).get("descricao") or ""
        except Exception:
            desc = ""
        nome = desc.capitalize() if desc else "descrição indisponível (sem internet ou CNAE inexistente)"
        extra = f' · nicho "{dono[d]}"' if d in dono else ""
        partes.append(f"<span><b>{d}</b> {nome}{extra}</span>")
    return HTMLResponse("<br>".join(partes))


@app.get("/ibge/cidades", response_class=HTMLResponse)
def ibge_cidades(uf: str = "RS"):
    uf = re.sub(r"[^A-Za-z]", "", uf)[:2].upper() or "RS"
    try:
        nomes = sorted(m["nome"] for m in _ibge(f"https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"))
    except Exception:
        nomes = dc.carregar_config().get("cidades", []) if uf == dc.carregar_config().get("uf") else []
    return HTMLResponse("".join(f'<option value="{n}">' for n in nomes))


@app.post("/executar/iniciar", response_class=HTMLResponse)
def executar_iniciar(request: Request, comando: str = Form(...), limite: int = Form(10), sem_web: str = Form(""), empresa_id: int = Form(0),
                     nicho: list[str] = Form([]), cnae: str = Form(""), cidades: str = Form(""), uf: str = Form(""),
                     rotulo: str = Form("")):
    nomes = {"descobrir": "Descobrir empresas", "enriquecer": "Enriquecer cadastro", "processar": "Pesquisar e escrever",
             "pesquisar": "Pesquisar uma empresa", "contatos": "Buscar sites e contatos", "status": "Status do funil"}
    if comando not in nomes:
        return HTMLResponse("comando inválido", status_code=400)
    args = [comando]
    if comando in ("enriquecer", "processar") or (comando == "contatos" and not empresa_id):
        args += ["--limite", str(max(1, min(limite, 1000)))]
    if empresa_id and comando in ("pesquisar", "contatos"): args += ["--id", str(empresa_id)]
    if sem_web: args.append("--sem-web")
    filtro = []
    if comando == "descobrir":
        cfg = dc.carregar_config()
        try:   # valida aqui para mostrar o erro na tela em vez de no log
            dc.filtrar(cfg, nicho or None, [x for x in cnae.split(",") if x.strip()], [x for x in re.split(r"[,;\n]", cidades) if x.strip()],
                       uf or None, rotulo or None)
        except ValueError as e:
            return render(request, "_log.html", t=TAREFA, aviso=str(e))
        for n in nicho: args += ["--nicho", n]
        if cnae.strip(): args += ["--cnae", cnae.strip()]; filtro.append(f"CNAE {cnae.strip()}")
        cid = ",".join(x.strip() for x in re.split(r"[,;\n]", cidades) if x.strip())
        if cid: args += ["--cidade", cid]; filtro.append(cid)
        if uf.strip() and uf.strip().upper() != cfg.get("uf"): args += ["--uf", uf.strip().upper()]; filtro.append(uf.strip().upper())
        if rotulo.strip(): args += ["--rotulo", rotulo.strip()]
        if nicho: filtro.insert(0, ", ".join(nicho))
    titulo = nomes[comando] + (f" — {' | '.join(filtro)}" if filtro else "")
    titulo = titulo if comando == "descobrir" else nomes[comando] + (f" (empresa {empresa_id})" if empresa_id else "")
    ok = TAREFA.iniciar(titulo, args)
    if empresa_id and request.headers.get("HX-Request"):
        return HTMLResponse(f'<span class="ok">{nomes[comando]} iniciada. Acompanhe em <a href="/executar">Executar</a> e recarregue a ficha ao terminar.</span>' if ok
                            else '<span class="aviso">Já há uma tarefa rodando.</span>')
    return render(request, "_log.html", t=TAREFA, aviso=None if ok else "Já há uma tarefa rodando. Aguarde ou pare a atual.")


@app.get("/executar/log", response_class=HTMLResponse)
def executar_log(request: Request):
    return render(request, "_log.html", t=TAREFA, aviso=None)


@app.get("/executar/status-mini", response_class=HTMLResponse)
def executar_status_mini(request: Request):
    return render(request, "_status_mini.html")


@app.post("/executar/parar", response_class=HTMLResponse)
def executar_parar(request: Request):
    TAREFA.parar(); time.sleep(0.5)
    return render(request, "_log.html", t=TAREFA, aviso=None)


# ------------------------------------------------------------------ rotas: empresas
@app.get("/empresas", response_class=HTMLResponse)
def empresas(request: Request, q: str = "", nicho: str = "", etapa: str = "", decisao: str = "", prioridade: str = "",
             contato: str = "", ordem: str = "capital", pagina_n: int = 1):
    where, params = ["true"], []
    if q:
        digitos = re.sub(r"\D", "", q) or q
        where.append("(nome ILIKE %s OR razao_social ILIKE %s OR cnpj LIKE %s)"); params += [f"%{q}%", f"%{q}%", f"%{digitos}%"]
    if nicho: where.append("nicho = %s"); params.append(nicho)
    if etapa: where.append("etapa = %s"); params.append(etapa)
    if decisao == "pendente": where.append("decisao IS NULL")
    elif decisao: where.append("decisao = %s"); params.append(decisao)
    if prioridade: where.append("prioridade = %s"); params.append(prioridade)
    if contato == "compras": where.append("email_compras IS NOT NULL")
    elif contato == "sem": where.append("(site IS NULL OR (email_inst IS NULL AND telefones IS NULL))")
    ordens = {"capital": "capital_social DESC NULLS LAST, id", "aderencia": "aderencia DESC NULLS LAST, id",
              "nome": "nome", "recentes": "atualizado_em DESC"}
    w = " AND ".join(where)
    total = consulta(f"SELECT count(*) AS n FROM empresas WHERE {w}", params, um=True)["n"]
    pagina_n = max(1, pagina_n)
    linhas = consulta(f"""SELECT id, nome, nicho, cidade, porte, capital_social, etapa, decisao, prioridade, aderencia, site,
               email_compras, email_inst, coalesce(telefones, telefone) AS tel, whatsapp
        FROM empresas WHERE {w} ORDER BY {ordens.get(ordem, ordens['capital'])} LIMIT %s OFFSET %s""",
                      params + [POR_PAGINA, (pagina_n - 1) * POR_PAGINA])
    nichos = [r["nicho"] for r in consulta("SELECT DISTINCT nicho FROM empresas WHERE nicho IS NOT NULL ORDER BY 1")]
    filtros = dict(q=q, nicho=nicho, etapa=etapa, decisao=decisao, prioridade=prioridade, contato=contato, ordem=ordem)
    ctx = dict(linhas=linhas, total=total, pagina_n=pagina_n, paginas=max(1, -(-total // POR_PAGINA)), nichos=nichos,
               etapas=ETAPAS, decisoes=DECISOES, filtros=filtros, pagina="empresas")
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "tabela":
        return render(request, "_tabela_empresas.html", **ctx)
    return render(request, "empresas.html", **ctx)


@app.get("/empresas/{eid}", response_class=HTMLResponse)
def empresa(request: Request, eid: int, msg: str = ""):
    e = consulta("SELECT * FROM empresas WHERE id = %s", (eid,), um=True)
    if not e:
        return HTMLResponse("Empresa não encontrada", status_code=404)
    contatos = consulta("SELECT * FROM contatos WHERE empresa_id = %s ORDER BY id", (eid,))
    msgs = consulta("""SELECT m.id, m.assunto, m.status, m.criado_em, m.enviado_em, c.nome AS contato, c.email
        FROM mensagens m JOIN contatos c ON c.id = m.contato_id WHERE c.empresa_id = %s ORDER BY m.criado_em DESC""", (eid,))
    abords = consulta("""SELECT a.*, c.nome AS contato_nome, %s::text AS empresa_nome FROM abordagens a
        LEFT JOIN contatos c ON c.id = a.contato_id
        WHERE a.empresa_id = %s AND a.status <> 'descartada' ORDER BY a.criado_em DESC""", (e["nome"], eid))
    sug = ab.sugerir(e, contatos, msgs, abords)
    return render(request, "empresa.html", e=e, contatos=contatos, msgs=msgs, aviso=msg, pagina="empresas",
                  rodando=TAREFA.rodando, sug=sug, abords=abords, canais=ab.CANAIS)


# ------------------------------------------------------------------ rotas: abordagem (próximo passo)
@app.post("/empresas/{eid}/abordagem", response_class=HTMLResponse)
def abordagem_gerar(request: Request, eid: int, canal: str = Form(...), contato_id: int = Form(0),
                    destino: str = Form(""), instrucao: str = Form("")):
    if canal not in ab.CANAIS:
        return HTMLResponse("canal inválido", status_code=400)
    e = consulta("SELECT * FROM empresas WHERE id = %s", (eid,), um=True)
    contato = consulta("SELECT * FROM contatos WHERE id = %s AND empresa_id = %s", (contato_id, eid), um=True) if contato_id else None
    if canal == "email" and not (contato and contato.get("email")):
        return render(request, "_abordagem.html", erro="Escolha um contato com e-mail.", a=None)
    if contato and contato.get("opt_out"):
        return render(request, "_abordagem.html", erro="Esse contato pediu opt-out.", a=None)
    try:
        r = ab.gerar(canal, e, contato, instrucao)
    except Exception as ex:
        return render(request, "_abordagem.html", erro=f"A IA não respondeu: {str(ex)[:200]}", a=None)
    if not r["texto"]:
        return render(request, "_abordagem.html", erro="A IA devolveu texto vazio. Tente de novo.", a=None)
    if canal == "email":            # e-mail passa pela fila de revisão, como os do pipeline
        with ag.conectar() as conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO mensagens (contato_id, canal, assunto, corpo, status, modelo_ia)
                           VALUES (%s, 'email', %s, %s, 'rascunho', %s) RETURNING id""",
                        (contato["id"], r["assunto"] or "Primeiro contato", r["texto"], os.getenv("LLM_MODEL") or ag.MODELO_PADRAO))
            mid = cur.fetchone()[0]
        return render(request, "_abordagem.html", erro=None, a=None, email=dict(r, id=mid, para=contato["email"],
                      verificacao=verificar(r["texto"], e["nome"])))
    with ag.conectar() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO abordagens (empresa_id, contato_id, canal, destino, texto, texto2, observacao)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (eid, contato["id"] if contato else None, canal, destino.strip() or None, r["texto"], r["texto2"] or None,
                     r["observacao"] or None))
        aid = cur.fetchone()[0]
    return render(request, "_abordagem.html", erro=None, a=abordagem_um(aid))


def abordagem_um(aid):
    return consulta("""SELECT a.*, c.nome AS contato_nome, e.nome AS empresa_nome FROM abordagens a
                       LEFT JOIN contatos c ON c.id = a.contato_id JOIN empresas e ON e.id = a.empresa_id
                       WHERE a.id = %s""", (aid,), um=True)


@app.post("/abordagens/{aid}/{acao}", response_class=HTMLResponse)
def abordagem_acao(request: Request, aid: int, acao: str, texto: str = Form(None), texto2: str = Form(None),
                   nota: str = Form(None)):
    sets = {"salvar": "", "feita": ", status = 'feita', feito_em = now()",
            "respondeu": ", status = 'respondeu', resultado_em = now(), feito_em = coalesce(feito_em, now())",
            "sem_resposta": ", status = 'sem_resposta', resultado_em = now(), feito_em = coalesce(feito_em, now())",
            "descartar": ", status = 'descartada'"}
    if acao not in sets:
        return HTMLResponse("ação inválida", status_code=400)
    executa(f"""UPDATE abordagens SET texto = coalesce(%s::text, texto), texto2 = coalesce(%s::text, texto2),
                nota = coalesce(nullif(%s::text, ''), nota) {sets[acao]} WHERE id = %s""", (texto, texto2, nota, aid))
    if acao == "descartar":
        return HTMLResponse("")
    return render(request, "_abordagem.html", erro=None, a=abordagem_um(aid), salvo=acao)


@app.post("/empresas/{eid}/decisao")
def empresa_decisao(eid: int, decisao: str = Form(...), prioridade: str = Form("")):
    if decisao not in DECISOES:
        return HTMLResponse("decisão inválida", status_code=400)
    executa("""UPDATE empresas SET decisao = %s, prioridade = nullif(%s::text, ''),
               motivo = concat_ws(' | ', motivo, %s::text), atualizado_em = now() WHERE id = %s""",
            (decisao, prioridade, f"decisão manual: {decisao} em {datetime.now():%d/%m %H:%M}", eid))
    return RedirectResponse(f"/empresas/{eid}?msg=Decisão atualizada", status_code=303)


@app.post("/empresas/{eid}/site")
def empresa_site(eid: int, site: str = Form(...)):
    site = ag.normalizar_url(site) if site.strip() else None
    executa("UPDATE empresas SET site = %s, site_confirmado = %s, atualizado_em = now() WHERE id = %s",
            (site, bool(site), eid))
    return RedirectResponse(f"/empresas/{eid}?msg=Site salvo. Use 'Pesquisar agora' para gerar a análise e o rascunho.", status_code=303)


@app.post("/empresas/{eid}/contatos")
def contato_novo(eid: int, nome: str = Form(...), cargo: str = Form(""), email: str = Form(...), origem: str = Form(...)):
    if not origem.strip():
        return RedirectResponse(f"/empresas/{eid}?msg=Informe a origem do contato (LGPD).", status_code=303)
    executa("INSERT INTO contatos (empresa_id, nome, cargo, email, origem_dado) VALUES (%s, %s, %s, %s, %s)",
            (eid, nome.strip(), cargo.strip() or None, email.strip().lower(), origem.strip()))
    return RedirectResponse(f"/empresas/{eid}?msg=Contato adicionado. Na fila, escolha-o como destinatário.", status_code=303)


@app.post("/contatos/{cid}/optout")
def contato_optout(cid: int):
    c = consulta("SELECT empresa_id FROM contatos WHERE id = %s", (cid,), um=True)
    executa("UPDATE contatos SET opt_out = true, opt_out_em = now() WHERE id = %s", (cid,))
    executa("UPDATE mensagens SET status = 'descartado' WHERE contato_id = %s AND status IN ('rascunho', 'aprovado')", (cid,))
    return RedirectResponse(f"/empresas/{c['empresa_id']}?msg=Opt-out registrado. Esse contato não recebe mais nada.", status_code=303)


@app.post("/mensagens/{mid}/respondido")
def msg_respondido(mid: int):
    m = consulta("SELECT c.empresa_id FROM mensagens m JOIN contatos c ON c.id = m.contato_id WHERE m.id = %s", (mid,), um=True)
    executa("UPDATE mensagens SET status = 'respondido' WHERE id = %s", (mid,))
    return RedirectResponse(f"/empresas/{m['empresa_id']}?msg=Marcado como respondido.", status_code=303)


# ------------------------------------------------------------------ rotas: fila de revisão
@app.get("/fila", response_class=HTMLResponse)
def fila(request: Request):
    ids = [r["id"] for r in consulta("""SELECT m.id FROM mensagens m JOIN contatos c ON c.id = m.contato_id
        JOIN empresas e ON e.id = c.empresa_id WHERE m.status = 'rascunho' AND c.opt_out = false
        ORDER BY CASE e.prioridade WHEN 'A' THEN 0 WHEN 'B' THEN 1 ELSE 2 END, e.capital_social DESC NULLS LAST, m.criado_em""")]
    aprovados = consulta(SQL_MSG + " WHERE m.status = 'aprovado' AND c.opt_out = false ORDER BY m.id")
    return render(request, "fila.html", cards=[mensagem(i) for i in ids], aprovados=aprovados, pagina="fila")


def card(request, mid, aviso=None):
    m = mensagem(mid)
    return render(request, "_card.html", m=m, aviso=aviso)


@app.post("/fila/{mid}/salvar", response_class=HTMLResponse)
def fila_salvar(request: Request, mid: int, assunto: str = Form(...), corpo: str = Form(...)):
    executa("UPDATE mensagens SET assunto = %s, corpo = %s WHERE id = %s", (assunto.strip(), corpo.strip().replace("\r\n", "\n"), mid))
    return card(request, mid, "Salvo.")


@app.post("/fila/{mid}/aprovar", response_class=HTMLResponse)
def fila_aprovar(request: Request, mid: int, assunto: str = Form(...), corpo: str = Form(...)):
    executa("UPDATE mensagens SET assunto = %s, corpo = %s, status = 'aprovado' WHERE id = %s",
            (assunto.strip(), corpo.strip().replace("\r\n", "\n"), mid))
    m = mensagem(mid)
    return render(request, "_card_fechado.html", m=m, estado="aprovado")


@app.post("/fila/{mid}/descartar", response_class=HTMLResponse)
def fila_descartar(request: Request, mid: int):
    executa("UPDATE mensagens SET status = 'descartado' WHERE id = %s", (mid,))
    return render(request, "_card_fechado.html", m=mensagem(mid), estado="descartado")


@app.post("/fila/{mid}/voltar", response_class=HTMLResponse)
def fila_voltar(request: Request, mid: int):
    executa("UPDATE mensagens SET status = 'rascunho' WHERE id = %s", (mid,))
    return card(request, mid)


@app.post("/fila/{mid}/destinatario", response_class=HTMLResponse)
def fila_destinatario(request: Request, mid: int, contato_id: int = Form(...), corpo: str = Form(...)):
    c = consulta("SELECT nome FROM contatos WHERE id = %s", (contato_id,), um=True)
    novo = aplicar_saudacao(corpo.replace("\r\n", "\n"), c["nome"] if c else "")
    executa("UPDATE mensagens SET contato_id = %s, corpo = %s WHERE id = %s", (contato_id, novo, mid))
    return card(request, mid, "Destinatário trocado e saudação ajustada.")


@app.post("/fila/{mid}/reescrever", response_class=HTMLResponse)
def fila_reescrever(request: Request, mid: int, instrucao: str = Form(""), assunto: str = Form(...), corpo: str = Form(...)):
    m = mensagem(mid)
    m["assunto"], m["corpo"] = assunto.strip(), corpo.strip().replace("\r\n", "\n")
    try:
        novo_assunto, novo_corpo = reescrever_ia(m, instrucao.strip())
    except Exception as e:
        return card(request, mid, f"Não consegui reescrever: {str(e)[:160]}")
    executa("UPDATE mensagens SET assunto = %s, corpo = %s WHERE id = %s", (novo_assunto, novo_corpo, mid))
    return card(request, mid, "Reescrito pela IA. Confira antes de aprovar.")


@app.get("/fila/exportar")
def fila_exportar():
    aprovados = consulta(SQL_MSG + " WHERE m.status = 'aprovado' AND c.opt_out = false ORDER BY m.id")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for m in aprovados:
            em = EmailMessage()
            em["To"] = m["email"]; em["Subject"] = m["assunto"]; em["Date"] = formatdate(localtime=True)
            em["X-Unsent"] = "1"
            em.set_content(m["corpo"])
            z.writestr(f"{m['id']:05d}-{ag.slug(m['empresa'])}.eml", bytes(em))
    buf.seek(0)
    nome = f"emails-aprovados-{datetime.now():%Y%m%d-%H%M}.zip"
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@app.post("/fila/enviados")
def fila_enviados():
    executa("UPDATE mensagens SET status = 'enviado', enviado_em = now() WHERE status = 'aprovado'")
    return RedirectResponse("/fila", status_code=303)


# ------------------------------------------------------------------ início
def main():
    import uvicorn
    try:
        garantir_banco()
    except Exception as e:
        print(f"ERRO: não consegui acessar o banco ({e}).\nO Docker Desktop está aberto? Rode: docker compose up -d")
        sys.exit(1)
    no_container = bool(os.getenv("CRM_PORTA_INTERNA"))
    porta = int(os.getenv("CRM_PORTA_INTERNA") or os.getenv("CRM_PORTA", "8000"))
    host = os.getenv("CRM_HOST", "127.0.0.1")       # no container: 0.0.0.0 (a porta só é publicada em 127.0.0.1)
    url = f"http://127.0.0.1:{os.getenv('CRM_PORTA', porta)}"
    print(f"CRM {ag.empresa_nome()} em {url}" + ("" if no_container else "  (feche esta janela para encerrar)"), flush=True)
    if os.getenv("CRM_ABRIR", "1") != "0" and not no_container:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=porta, log_level="warning")


if __name__ == "__main__":
    main()
