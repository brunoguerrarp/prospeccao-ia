#!/usr/bin/env python3
"""
Pesquisador de sites e contatos.

- achar_site(): domínio do e-mail da Receita -> palpites pelo nome -> busca na web (OpenRouter web_search).
  A página precisa citar o nome da empresa; "confiável" quando também cita cidade ou CNPJ.
- coletar_contatos(): percorre páginas de contato, compras, suprimentos e "seja fornecedor" e extrai
  telefones, WhatsApp e e-mails (inclusive os protegidos pelo Cloudflare). Compras vem primeiro.
- Nada que a IA de busca devolver é gravado sem aparecer numa página que abrimos (contra invenção).
"""
import json
import os
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

import agente_prospeccao as ag
from descoberta import (EMAILS_GENERICOS, PALAVRAS_CONTABIL, STOP, sem_acento, so_digitos, tokens_nome)

PAGINAS_CONTATO = ("contato", "fale-conosco", "faleconosco", "contact", "atendimento", "compras", "suprimento",
                   "fornecedor", "seja-fornecedor", "supply", "procurement", "onde-estamos", "localizacao", "unidades")
GRUPOS_EMAIL = [
    ("compras", ("compras", "compra", "suprimento", "suprimentos", "purchasing", "procurement", "fornecedor",
                 "fornecedores", "supply", "aquisic", "materiais")),
    ("comercial", ("comercial", "vendas", "sales", "orcamento", "negocios")),
    ("geral", ("contato", "faleconosco", "atendimento", "sac", "info", "relacionamento", "comunicacao", "recepcao")),
    ("engenharia", ("engenharia", "projetos", "manutencao", "industrial", "producao")),
]
EVITAR = ("rh", "curriculo", "vagas", "trabalheconosco", "trabalhe", "recrutamento", "nfe", "nf-e", "xml", "fiscal",
          "financeiro", "cobranca", "contabil", "noreply", "no-reply", "naoresponda", "privacidade", "lgpd", "dpo",
          "ouvidoria", "juridico", "webmaster", "suporte.ti")
RE_EMAIL = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
RE_FONE = re.compile(r"(?<!\d)(?:\+?55[\s.\-]?)?\(?0?([1-9]{2})\)?[\s.\-]?(9?\d{4})[\s.\-](\d{4})(?!\d)")
RE_0800 = re.compile(r"(?<!\d)0[\s.\-]?800[\s.\-]?(\d{3})[\s.\-]?(\d{4})(?!\d)")
RE_WA = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=|whatsapp\.com/send\?phone=)\+?(\d{10,13})")


# ---------------------------------------------------------------- site
def _tokens_todos(emp):
    t = tokens_nome(emp.get("nome_fantasia") or "") + tokens_nome(emp.get("razao_social") or "")
    return [x for i, x in enumerate(t) if x not in t[:i] and len(x) >= 4]


def nivel_site(html, emp, url=""):
    """0 = não é da empresa; 1 = cita o nome; 2 = cita o nome e (cidade ou CNPJ)."""
    txt = sem_acento(ag.extrair_texto(html)).lower()
    dom = urlparse(url).netloc.lower()
    toks = _tokens_todos(emp)
    if not toks:
        return 0
    nome_ok = any(t in txt for t in toks[:3]) or any(t in dom for t in toks[:3])
    if not nome_ok:
        return 0
    cidade = sem_acento(emp.get("municipio") or emp.get("cidade") or "").lower()
    cnpj = emp.get("cnpj") or ""
    if (cidade and cidade in txt) or (cnpj and cnpj in so_digitos(txt)) or (cnpj[:8] and cnpj[:8] in so_digitos(txt)):
        return 2
    return 1


def _abrir(url, timeout=12):
    try:
        return ag.baixar(url, timeout=timeout)
    except Exception:
        return None


def candidatos_dominio(emp):
    cands = []
    email = (emp.get("email") or "").lower()
    if "@" in email:
        dom = email.split("@")[1]
        if not any(g in dom for g in EMAILS_GENERICOS) and not any(c in dom for c in PALAVRAS_CONTABIL):
            cands.append(dom)
    for nome in (emp.get("nome_fantasia"), emp.get("razao_social")):
        if not nome: continue
        bruto = [w for w in re.findall(r"[a-z0-9]+", sem_acento(nome).lower())
                 if w not in ("ltda", "sa", "s", "a", "me", "epp", "eireli", "de", "da", "do", "dos", "das", "e", "cia")]
        limpo = tokens_nome(nome)
        for base in filter(None, ["".join(limpo[:2]), limpo[0] if limpo else "", "".join(bruto[:2]), "".join(bruto[:3])]):
            cands += [f"{base}.com.br", f"{base}.ind.br", f"{base}.com"]
    vistos = []
    for c in cands:
        if c and c not in vistos and len(c) <= 40: vistos.append(c)
    return vistos[:12]


def _llm_web(pergunta, modelo):
    """Chamada ao OpenRouter com busca na web. Devolve (texto, fontes)."""
    from openai import OpenAI
    chave = (os.getenv("LLM_API_KEY") or "").strip().strip('"')
    if not chave:
        return "", []
    cli = OpenAI(base_url=(os.getenv("LLM_BASE_URL") or "https://openrouter.ai/api/v1").strip(), api_key=chave)
    modelo = modelo or os.getenv("LLM_MODEL") or ag.MODELO_PADRAO
    tentativas = [
        {"tools": [{"type": "openrouter:web_search", "max_total_results": 8}]},   # formato atual
        {"extra_body": {"plugins": [{"id": "web", "max_results": 6}]}},            # formato antigo
    ]
    for extra in tentativas:
        try:
            resp = cli.chat.completions.create(model=modelo, temperature=0, max_tokens=int(os.getenv("LLM_MAX_TOKENS") or 4000),
                                               messages=[{"role": "user", "content": pergunta}], **extra)
            msg = resp.choices[0].message
            fontes = []
            for a in (getattr(msg, "annotations", None) or []):
                try:
                    u = a.get("url_citation", {}).get("url") if isinstance(a, dict) else a.url_citation.url
                    if u: fontes.append(u)
                except Exception:
                    pass
            return msg.content or "", fontes
        except Exception:
            continue
    return "", []


def _json(txt):
    ini, fim = txt.find("{"), txt.rfind("}")
    if ini == -1: return {}
    try:
        return json.loads(txt[ini:fim + 1])
    except Exception:
        return {}


def buscar_na_web(emp, modelo=None):
    nome = emp.get("nome_fantasia") or emp.get("razao_social")
    pergunta = (
        f"Pesquise na web a empresa brasileira {emp.get('razao_social') or nome} "
        f"(nome fantasia: {emp.get('nome_fantasia') or '-'}, CNPJ {emp.get('cnpj') or '-'}, "
        f"{emp.get('municipio') or emp.get('cidade') or '-'}/{emp.get('uf') or 'RS'}).\n"
        "Quero: o site oficial, telefones, WhatsApp e e-mails de contato — principalmente do setor de COMPRAS / "
        "SUPRIMENTOS / cadastro de fornecedores. Use só o que estiver publicado; não deduza nem invente.\n"
        'Responda SOMENTE JSON: {"site": "https://... ou vazio", "telefones": [], "whatsapp": [], '
        '"emails": [], "email_compras": "", "paginas": ["urls onde achou os contatos"]}')
    texto, fontes = _llm_web(pergunta, modelo)
    d = _json(texto)
    paginas = [p for p in (d.get("paginas") or []) if isinstance(p, str)] + fontes
    return d, list(dict.fromkeys(paginas))[:5]


def achar_site(emp, modelo=None, usar_web=True, log=print):
    """Devolve (url, html, via, nivel, dados_web, paginas_web)."""
    melhor = (None, None, None, 0)
    for dom in candidatos_dominio(emp):
        for url in (f"https://{dom}", f"https://www.{dom}"):
            html = _abrir(url)
            if not html: continue
            n = nivel_site(html, emp, url)
            if n == 2:
                return url, html, "domínio", 2, {}, []
            if n > melhor[3]:
                melhor = (url, html, "domínio", n)
    dados, paginas = {}, []
    if usar_web:
        log("    buscando site e contatos na web ...")
        dados, paginas = buscar_na_web(emp, modelo)
        cands = [dados.get("site")] if dados.get("site") else []
        cands += [f"{urlparse(p).scheme}://{urlparse(p).netloc}" for p in paginas if p.startswith("http")]
        for url in dict.fromkeys(c for c in cands if c):
            url = ag.normalizar_url(url)
            if any(x in url for x in ("cnpj", "econodata", "casadosdados", "linkedin", "facebook", "instagram",
                                      "solutudo", "guiamais", "apontador", "telelistas", "google.")):
                continue                              # diretórios e redes sociais não são o site oficial
            html = _abrir(url)
            if not html: continue
            n = nivel_site(html, emp, url)
            if n > melhor[3]:
                melhor = (url, html, "busca web", n)
            if n == 2: break
    url, html, via, n = melhor
    return url, html, via, n, dados, paginas


# ---------------------------------------------------------------- contatos
def _decodificar_cf(hexstr):
    try:
        chave = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ chave) for i in range(2, len(hexstr), 2))
    except Exception:
        return ""


def _fone_fmt(ddd, a, b):
    return f"({ddd}) {a}-{b}"


def extrair(html):
    """Telefones, WhatsApp e e-mails de uma página."""
    emails, fones, wa = set(), set(), set()
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup.select("[data-cfemail]"):
        e = _decodificar_cf(tag.get("data-cfemail", ""))
        if "@" in e: emails.add(e.lower())
    for a in soup.find_all("a", href=True):
        h = a["href"]
        if h.lower().startswith("mailto:"):
            emails.add(h[7:].split("?")[0].strip().lower())
        elif h.lower().startswith("tel:"):
            d = so_digitos(h)
            if d.startswith("55") and len(d) >= 12: d = d[2:]
            d = d.lstrip("0")
            if d.startswith("800") and len(d) == 10: fones.add(f"0800 {d[3:6]} {d[6:]}")
            elif len(d) in (10, 11): fones.add(_fone_fmt(d[:2], d[2:-4], d[-4:]))
        if "cdn-cgi/l/email-protection#" in h:
            e = _decodificar_cf(h.split("#", 1)[1])
            if "@" in e: emails.add(e.lower())
        for m in RE_WA.finditer(h):
            d = m.group(1)
            if d.startswith("55"): d = d[2:]
            if len(d) in (10, 11): wa.add(_fone_fmt(d[:2], d[2:-4], d[-4:]))
    texto = soup.get_text(" ", strip=True)
    for e in RE_EMAIL.findall(texto):
        emails.add(e.lower().strip("."))
    for m in RE_FONE.finditer(texto):
        ddd, a, b = m.groups()
        if 11 <= int(ddd) <= 99 and not a.startswith("0"):
            fones.add(_fone_fmt(ddd, a, b))
    for m in RE_0800.finditer(texto):
        fones.add(f"0800 {m.group(1)} {m.group(2)}")
    emails = {e for e in emails if not e.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"))
              and "sentry" not in e and "example" not in e and "wixpress" not in e}
    return emails, fones, wa


def grupo_email(e):
    local = sem_acento(e.split("@")[0]).lower()
    if any(x in local for x in EVITAR): return "evitar"
    for nome, chaves in GRUPOS_EMAIL:
        if any(k in local for k in chaves): return nome
    return "outro"


def _links_contato(html, base):
    soup = BeautifulSoup(html or "", "html.parser")
    dom = urlparse(base).netloc.lower().removeprefix("www.")
    achados = []
    for a in soup.find_all("a", href=True):
        alvo = urljoin(base, a["href"]).split("#")[0]
        if urlparse(alvo).netloc.lower().removeprefix("www.") != dom: continue
        texto = sem_acento((a.get_text() or "") + " " + urlparse(alvo).path).lower()
        if any(p in texto for p in PAGINAS_CONTATO) and alvo not in achados and alvo.rstrip("/") != base.rstrip("/"):
            achados.append(alvo)
    prio = lambda u: 0 if any(k in u.lower() for k in ("compra", "suprimento", "fornecedor", "supply", "procurement")) else 1
    return sorted(achados, key=prio)[:5]


def coletar_contatos(site, html_home, dados_web=None, paginas_web=None, log=print):
    """Devolve dict com telefones, whatsapp, emails (por grupo), email_compras, email_preferido e fontes."""
    dom = urlparse(site).netloc.lower().removeprefix("www.")
    paginas = {site: html_home}
    for link in _links_contato(html_home, site):
        h = _abrir(link)
        if h: paginas[link] = h
    for p in (paginas_web or [])[:3]:                  # páginas que a busca citou (podem ser externas)
        if p not in paginas:
            h = _abrir(p)
            if h: paginas[p] = h
    emails, fones, wa, fonte = set(), set(), set(), {}
    for url, h in paginas.items():
        e, f, w = extrair(h)
        for x in e: fonte.setdefault(x, url)
        for x in f | w: fonte.setdefault(x, url)
        emails |= e; fones |= f; wa |= w

    # o que a IA de busca devolveu só vale se aparecer em alguma página aberta (contra invenção)
    if dados_web:
        tudo = " ".join(sem_acento(ag.extrair_texto(h)).lower() for h in paginas.values())
        digitos = so_digitos(tudo)
        brutos = " ".join(paginas.values()).lower()
        for e in [dados_web.get("email_compras")] + list(dados_web.get("emails") or []):
            if isinstance(e, str) and "@" in e and (e.lower() in tudo or e.lower() in brutos):
                emails.add(e.lower())
        for t in list(dados_web.get("telefones") or []) + list(dados_web.get("whatsapp") or []):
            d = so_digitos(t)
            if d.startswith("55") and len(d) >= 12: d = d[2:]
            if len(d) in (10, 11) and d in digitos:
                fones.add(_fone_fmt(d[:2], d[2:-4], d[-4:]))

    por_grupo = {}
    for e in sorted(emails):
        g = grupo_email(e)
        if g == "evitar": continue
        por_grupo.setdefault(g, []).append(e)
    def mesmo_dominio(e): return e.split("@")[1].endswith(dom) or dom.endswith(e.split("@")[1])
    def escolher(grupo):
        lst = sorted(por_grupo.get(grupo, []), key=lambda e: (not mesmo_dominio(e), any(g in e for g in EMAILS_GENERICOS)))
        return lst[0] if lst else None
    compras = escolher("compras")
    preferido = compras or escolher("comercial") or escolher("geral") or escolher("engenharia") or escolher("outro")
    return {
        "telefones": sorted(fones)[:6], "whatsapp": sorted(wa)[:3],
        "emails": {g: v for g, v in por_grupo.items()}, "email_compras": compras, "email_preferido": preferido,
        "fonte": {e: fonte.get(e, "") for lst in por_grupo.values() for e in lst},
        "paginas_lidas": list(paginas.keys()),
    }
