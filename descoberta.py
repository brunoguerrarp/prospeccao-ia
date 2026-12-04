#!/usr/bin/env python3
"""
Descoberta e enriquecimento de empresas-alvo, sem digitação manual.

1. descobrir():   Casa dos Dados (busca pública) por CNAE + UF (+ cidade quando passa de 20 resultados)
2. enriquecer():  dados públicos do CNPJ (minhareceita.org, com BrasilAPI de reserva)
3. achar_site():  domínio do e-mail da Receita -> nome da empresa .com.br/.com -> busca na web (OpenRouter)
4. email_institucional(): e-mail publicado no próprio site (contato@, comercial@ ...)
5. qualificar_cadastro(): regras de porte, capital, situação e lista de exclusão
"""
import json
import os
import re
import time
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import requests

import agente_prospeccao as ag

BASE = Path(__file__).resolve().parent
CASA_URL = "https://api.casadosdados.com.br/v5/public/cnpj/pesquisa"
UA = ag.UA
EMAILS_GENERICOS = ("gmail.", "hotmail.", "yahoo.", "outlook.", "live.", "bol.", "uol.", "terra.", "icloud.")
PALAVRAS_CONTABIL = ("contab", "contad", "escritorio", "assessoria", "fiscal")
PREFERENCIA_EMAIL = ("comercial", "vendas", "contato", "faleconosco", "atendimento", "sac", "engenharia", "info")
EVITAR_EMAIL = ("rh", "curriculo", "vagas", "trabalhe", "nfe", "nf-e", "xml", "financeiro", "cobranca",
                "noreply", "no-reply", "privacidade", "lgpd", "dpo", "ouvidoria")


def carregar_config():
    return json.loads(ag.arquivo_local("config_prospeccao.json").read_text(encoding="utf-8-sig"))


def so_digitos(s): return re.sub(r"\D", "", str(s or ""))


def sem_acento(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


# ---------------------------------------------------------------- 1. descoberta
def _achar_lista(obj):
    """Procura, em qualquer nível do JSON, a primeira lista de objetos que tenham 'cnpj'."""
    if isinstance(obj, list):
        if obj and isinstance(obj[0], dict) and any("cnpj" in k.lower() for k in obj[0]):
            return obj
        for it in obj:
            r = _achar_lista(it)
            if r: return r
    elif isinstance(obj, dict):
        for v in obj.values():
            r = _achar_lista(v)
            if r: return r
    return None


def _achar_total(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in ("total", "count", "quantidade") and isinstance(v, (int, float)):
                return int(v)
        for v in obj.values():
            t = _achar_total(v)
            if t is not None: return t
    return None


def _campo(d, *nomes):
    for n in nomes:
        for k, v in d.items():
            if k.lower() == n and v not in (None, ""):
                return v
    return None


def buscar_casa(cnae, uf, municipio=None, debug=False, pagina=1):
    body = {"codigo_atividade_principal": [cnae], "situacao_cadastral": ["ATIVA"], "uf": [uf],
            "limite": 20, "pagina": pagina}
    if municipio:
        body["municipio"] = [municipio]
    r = requests.post(CASA_URL, json=body, timeout=25,
                      headers={"User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"})
    r.raise_for_status()
    data = r.json()
    if debug:
        (BASE / "saida").mkdir(exist_ok=True)
        (BASE / "saida" / "debug_casadosdados.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    itens = _achar_lista(data) or []
    out = []
    for it in itens:
        cnpj = so_digitos(_campo(it, "cnpj"))
        if len(cnpj) != 14: continue
        out.append({"cnpj": cnpj,
                    "razao_social": _campo(it, "razao_social", "razao", "nome_empresarial") or "",
                    "nome_fantasia": _campo(it, "nome_fantasia", "fantasia") or "",
                    "municipio": _campo(it, "municipio", "cidade") or municipio or ""})
    return out, _achar_total(data)


def normalizar_cidade(c):
    return re.sub(r"\s+", " ", sem_acento(c or "").upper().replace("'", " ")).strip()


def filtrar(config, nichos=None, cnaes=None, cidades=None, uf=None, rotulo=None):
    """Copia da config só com o que foi pedido. CNAE fora da config vira nicho 'rotulo' (ou 'CNAE 1234567').
    Com cidades informadas, a busca vai direto cidade por cidade."""
    cfg = dict(config)
    if uf:
        cfg["uf"] = uf.strip().upper()[:2]
    origem = config["nichos"]
    if nichos:
        faltando = [n for n in nichos if n not in origem]
        if faltando:
            raise ValueError(f"nicho não existe na config: {', '.join(faltando)}")
        cfg["nichos"] = {n: origem[n] for n in nichos}
    if cnaes:
        dono = {c: n for n, lst in origem.items() for c in lst}
        novos = {}
        for c in cnaes:
            d = so_digitos(c)
            if len(d) != 7:
                raise ValueError(f"CNAE inválido: {c!r} (use os 7 dígitos, ex.: 2451200 ou 2451-2/00)")
            nome = dono.get(d) or (rotulo.strip() if rotulo and rotulo.strip() else f"CNAE {d}")
            novos.setdefault(nome, []).append(d)
        cfg["nichos"] = novos if not nichos else {**cfg["nichos"], **novos}
    if cidades:
        cfg["cidades"] = [normalizar_cidade(c) for c in cidades if c.strip()]
        cfg["so_cidades"] = True
    return cfg


def _por_cidades(cnae, nicho, uf, cidades, log, pausa, debug):
    lista = []
    for cid in cidades:
        try:
            l2, tot = buscar_casa(cnae, uf, cid, debug=debug)
            debug = False
            vistos = {e["cnpj"] for e in l2}
            pag = 2
            while tot and len(vistos) < tot and pag <= 10:     # tenta as próximas páginas
                time.sleep(pausa)
                try:
                    mais, _ = buscar_casa(cnae, uf, cid, pagina=pag)
                except Exception:
                    break
                novos = [e for e in mais if e["cnpj"] not in vistos]
                if not novos:
                    break                                       # página repetida ou vazia: o site não pagina
                l2 += novos; vistos |= {e["cnpj"] for e in novos}; pag += 1
            lista += l2
            aviso = f" (a busca gratuita só entregou {len(l2)} de {tot})" if tot and tot > len(l2) else ""
            log(f"    {cid}: {len(l2)} empresa(s){aviso}")
        except Exception as e:
            log(f"    {cid}: erro ({e})")
        time.sleep(pausa)
    return lista


def descobrir(config, log=print, pausa=1.2, debug=False, ao_terminar_cnae=None):
    """Devolve lista de candidatas {cnpj, razao_social, nome_fantasia, municipio, nicho, cnae}.
    Com config['so_cidades'] busca direto nas cidades; senão tenta o estado e, se passar de 20, cidade por cidade."""
    uf, achadas = config["uf"], {}
    for nicho, cnaes in config["nichos"].items():
        for cnae in cnaes:
            if config.get("so_cidades"):
                log(f"  CNAE {cnae} ({nicho}) em {len(config['cidades'])} cidade(s) de {uf}:")
                lista = _por_cidades(cnae, nicho, uf, config["cidades"], log, pausa, debug)
            else:
                try:
                    lista, total = buscar_casa(cnae, uf, debug=debug)
                except Exception as e:
                    log(f"  CNAE {cnae}: erro na busca ({e})"); continue
                time.sleep(pausa)
                if total is not None and total > len(lista):
                    log(f"  CNAE {cnae} ({nicho}): {total} em {uf}, buscando cidade por cidade ...")
                    lista = _por_cidades(cnae, nicho, uf, config["cidades"], log, pausa, False)
                else:
                    log(f"  CNAE {cnae} ({nicho}): {len(lista)} empresa(s)")
            debug = False
            novas_cnae = []
            for e in lista:
                e.update(nicho=nicho, cnae=cnae)
                if e["cnpj"] not in achadas:
                    achadas[e["cnpj"]] = e; novas_cnae.append(e)
            if ao_terminar_cnae and novas_cnae:
                ao_terminar_cnae(novas_cnae)
    return list(achadas.values())


# ---------------------------------------------------------------- 2. enriquecimento
def enriquecer(cnpj):
    for url in (f"https://minhareceita.org/{cnpj}", f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}"):
        try:
            r = requests.get(url, timeout=(5, 12), headers={"User-Agent": UA, "Accept": "application/json"})
            if r.status_code == 200:
                d = r.json()
                return {
                    "razao_social": d.get("razao_social") or "",
                    "nome_fantasia": d.get("nome_fantasia") or "",
                    "capital_social": float(d.get("capital_social") or 0),
                    "porte": d.get("porte") or d.get("descricao_porte") or "",
                    "situacao": d.get("descricao_situacao_cadastral") or "",
                    "municipio": d.get("municipio") or "",
                    "uf": d.get("uf") or "",
                    "email": (d.get("email") or "").strip().lower(),
                    "telefone": d.get("ddd_telefone_1") or "",
                    "matriz": d.get("identificador_matriz_filial") in (1, "1", None),
                }
        except Exception:
            continue
    return None


# ---------------------------------------------------------------- 3. site oficial
STOP = {"ltda", "sa", "s/a", "s.a", "me", "epp", "eireli", "industria", "industrial", "comercio", "de", "da", "do",
        "e", "dos", "das", "e", "cia", "companhia", "brasil", "brasileira", "fabrica", "metalurgica", "importacao",
        "exportacao", "implementos", "agricolas", "maquinas", "equipamentos", "pecas", "frigorifico", "alimentos"}


def tokens_nome(nome):
    ws = re.findall(r"[a-z0-9]+", sem_acento(nome).lower())
    return [w for w in ws if w not in STOP and len(w) >= 3]


def nome_curto(emp):
    return (emp.get("nome_fantasia") or emp.get("razao_social") or "").strip().title()


def validar_site(url, emp):
    """Confere se a página parece ser da empresa: nome e (cidade ou CNPJ)."""
    try:
        html = ag.baixar(url, timeout=12)
    except Exception:
        return None
    txt = sem_acento(ag.extrair_texto(html)).lower()
    toks = tokens_nome(emp.get("nome_fantasia") or "") or tokens_nome(emp.get("razao_social") or "")
    if not toks or toks[0] not in txt:
        return None
    cidade = sem_acento(emp.get("municipio") or "").lower()
    cnpj = emp.get("cnpj", "")
    cnpj_fmt = f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}" if len(cnpj) == 14 else "x"
    if (cidade and cidade in txt) or cnpj in so_digitos(txt) or cnpj_fmt in txt:
        return html
    return None


def candidatos_dominio(emp):
    cands = []
    email = emp.get("email") or ""
    if "@" in email:
        dom = email.split("@")[1]
        if not any(g in dom for g in EMAILS_GENERICOS) and not any(c in dom for c in PALAVRAS_CONTABIL):
            cands.append(dom)
    for nome in (emp.get("nome_fantasia"), emp.get("razao_social")):
        t = tokens_nome(nome or "")
        if t:
            cands += [f"{t[0]}.com.br", f"{''.join(t[:2])}.com.br", f"{t[0]}.ind.br", f"{t[0]}.com"]
    vistos = []
    for c in cands:
        if c not in vistos: vistos.append(c)
    return vistos


def buscar_site_web(emp, modelo):
    """Último recurso: busca na web pelo OpenRouter (cobra por busca)."""
    from openai import OpenAI
    chave = (os.getenv("LLM_API_KEY") or "").strip()
    if not chave: return []
    cli = OpenAI(base_url=(os.getenv("LLM_BASE_URL") or "https://openrouter.ai/api/v1").strip(), api_key=chave)
    pergunta = (f"Qual é o site oficial da empresa brasileira {emp.get('razao_social')} "
                f"(nome fantasia: {emp.get('nome_fantasia') or '-'}, CNPJ {emp.get('cnpj')}, "
                f"{emp.get('municipio')}/{emp.get('uf') or 'RS'})? Responda só JSON: "
                '{"sites": ["https://..."]} com até 3 candidatos, ou {"sites": []} se não achar.')
    try:
        resp = cli.chat.completions.create(model=modelo, temperature=0, max_tokens=2000,
                                           messages=[{"role": "user", "content": pergunta}],
                                           extra_body={"plugins": [{"id": "web", "max_results": 5}]})
        txt = resp.choices[0].message.content or ""
        ini, fim = txt.find("{"), txt.rfind("}")
        return json.loads(txt[ini:fim + 1]).get("sites", []) if ini != -1 else []
    except Exception:
        return []


def achar_site(emp, modelo, usar_web=True, log=print):
    """Compatibilidade: a busca nova fica em contatos.py. Devolve (url, html, via)."""
    import contatos as ct
    url, html, via, nivel, _, _ = ct.achar_site(emp, modelo, usar_web, log)
    return (url, html, via) if nivel >= 1 else (None, None, None)


# ---------------------------------------------------------------- 4. e-mail institucional
def email_institucional(site, html_home):
    dom = urlparse(site).netloc.lower().removeprefix("www.")
    paginas = [html_home]
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_home, "html.parser")
        for a in soup.find_all("a", href=True):
            h = a["href"].lower()
            if h.startswith("mailto:"):
                paginas.append(h[7:])
            elif any(p in h for p in ("contato", "fale-conosco", "faleconosco", "contact")):
                try:
                    paginas.append(ag.baixar(ag.urljoin(site, a["href"]), timeout=12))
                except Exception:
                    pass
                break
    except Exception:
        pass
    achados = set()
    for p in paginas:
        for e in re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", p or ""):
            e = e.lower().strip(".")
            if e.endswith((".png", ".jpg", ".gif", ".svg", ".webp")) or "sentry" in e or "example" in e:
                continue
            achados.add(e)
    if not achados:
        return None
    def nota(e):
        local, d = e.split("@", 1)
        if any(x in local for x in EVITAR_EMAIL): return 99
        n = 50 if d.endswith(dom) or dom.endswith(d) else 80
        for i, pref in enumerate(PREFERENCIA_EMAIL):
            if pref in local: return n - 40 + i
        return n
    melhor = min(achados, key=nota)
    return melhor if nota(melhor) < 99 else None


# ---------------------------------------------------------------- 5. qualificação por cadastro
def qualificar_cadastro(emp, config):
    """Regras objetivas. Devolve (ok, motivo)."""
    nome = sem_acento(f"{emp.get('razao_social','')} {emp.get('nome_fantasia','')}").lower()
    for ex in config.get("excluir", []):
        if so_digitos(ex) == emp.get("cnpj") or (ex and sem_acento(ex).lower() in nome):
            return False, f"na lista de exclusão ({ex})"
    sit = (emp.get("situacao") or "ATIVA").upper()
    if sit and sit != "ATIVA":
        return False, f"situação cadastral {sit}"
    cap = emp.get("capital_social") or 0
    porte = (emp.get("porte") or "").upper()
    if "DEMAIS" in porte or cap >= config["capital_minimo"]:
        return True, ""
    if cap == 0 and not porte:
        return True, ""                     # sem informação: deixa a pesquisa decidir
    valor = "não informado" if cap == 0 else "R$ " + f"{cap:,.0f}".replace(",", ".")
    return False, f"porte pequeno (capital {valor}, porte {porte or '-'})"
    return True, ""


def origem_email(email, site):
    return f"E-mail institucional publicado em {site}, coletado em {date.today():%d/%m/%Y}"
