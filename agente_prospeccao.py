#!/usr/bin/env python3
"""
Agente de prospecção.

Lê o site de uma empresa, resume o que ela faz e gera um rascunho de e-mail de
primeiro contato. O rascunho é salvo no banco com status 'rascunho' — nada é enviado.

Exemplos:
  python agente_prospeccao.py --empresa "Metalúrgica Exemplo" --site exemplo.com.br --nicho "Autopeças" --cidade "Caxias do Sul/RS"

  python agente_prospeccao.py --empresa "Metalúrgica Exemplo" --site exemplo.com.br --nicho "Autopeças" ^
      --contato-nome "Maria Silva" --contato-cargo "Coordenadora de SST" ^
      --contato-email "maria@exemplo.com" --origem "Perfil público no LinkedIn, consultado em 01/12/2026"
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / ".env", override=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
PALAVRAS_LINKS = ("sobre", "quem-somos", "quemsomos", "a-empresa", "empresa", "institucional",
                  "about", "historia", "sustentabilidade", "seguranca", "unidades")
MAX_PAGINAS_EXTRAS = 3
MAX_CHARS = 12000
MODELO_PADRAO = "deepseek/deepseek-v4-flash-0731"


# ---------------------------------------------------------------- coleta do site
def normalizar_url(url):
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def baixar(url, timeout=15):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r.text


def extrair_texto(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
        tag.decompose()
    texto = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", texto)


def _dominio(url):
    return urlparse(url).netloc.lower().removeprefix("www.")


def links_relevantes(html, url_base):
    soup = BeautifulSoup(html, "html.parser")
    dominio = _dominio(url_base)
    achados = []
    for a in soup.find_all("a", href=True):
        destino = urljoin(url_base, a["href"]).split("#")[0]
        if _dominio(destino) != dominio:
            continue
        caminho = urlparse(destino).path.lower()
        if any(p in caminho for p in PALAVRAS_LINKS) and destino not in achados and destino != url_base:
            achados.append(destino)
        if len(achados) >= MAX_PAGINAS_EXTRAS:
            break
    return achados


def coletar_site(url):
    """Retorna (texto, paginas_lidas, erros)."""
    url = normalizar_url(url)
    partes, lidas, erros = [], [], []
    try:
        html = baixar(url)
    except Exception as e:
        return "", [], [f"{url}: {e}"]
    partes.append(f"### Página: {url}\n{extrair_texto(html)}")
    lidas.append(url)
    for link in links_relevantes(html, url):
        try:
            partes.append(f"### Página: {link}\n{extrair_texto(baixar(link))}")
            lidas.append(link)
        except Exception as e:
            erros.append(f"{link}: {e}")
    return "\n\n".join(partes)[:MAX_CHARS], lidas, erros


# ---------------------------------------------------------------- LLM
SISTEMA = """Você é analista de pré-vendas da {EMPRESA}. Sua tarefa: ler o texto do site de uma empresa,
resumir o que ela faz e redigir um e-mail curto de primeiro contato B2B para o destinatário indicado.

FATOS
1. Use apenas fatos que estão no texto do site ou no contexto da {EMPRESA}. Não invente números,
   unidades, clientes, certificações nem problemas da empresa.
2. Não calcule idade nem aniversário da empresa ("há 100 anos"). Se quiser citar, use só o ano de fundação.
3. Se o texto do site for curto ou genérico, diga isso e marque confianca como "baixa".

O QUE OFERECER
0. Se o contexto tiver a seção "Frentes de IA", a oferta principal do e-mail é IA aplicada: escolha UMA frente
   pela seção "IA por destinatário" e ligue-a a um processo real da empresa. Escreva "IA" ou "inteligência
   artificial" no corpo. Equipamentos e automação entram no máximo como complemento, em meia frase.
   Siga "Como falar de IA". As regras 4 e 4b valem para escolher o processo citado.
4. Escolha a oferta pelo que a empresa NÃO faz internamente. Se o site diz que ela desenvolve algo
   em casa (ex.: controladores, eletrônica, software próprio), não ofereça isso; ofereça outra frente
   do contexto (ex.: automação de chão de fábrica, estações de teste, equipamentos de apoio à produção).
4b. Ao citar um processo da empresa, use os "Processos típicos por nicho" do contexto e escolha um que
   combine com a unidade citada (ex.: em fundição fale de inspeção ou rebarbação, nunca de montagem).
5. Fale com o destinatário: para Engenharia/Manufatura, fale de processo e linha; para Manutenção,
   de equipamento e disponibilidade; para Diretoria, de operação e custo. Sem prometer números.
5b. Para Compras / Suprimentos: com foco em IA, fale de IA nas rotinas de compras (cotações, comparação de
   propostas, leitura de pedidos); sem foco em IA, apresente a {EMPRESA} pelo que está em "O que entregamos" no
   contexto. Nos dois casos, escopo e prazo definidos em proposta, e use a pergunta sobre o cadastro de
   fornecedores. Não entre em detalhes técnicos de processo.
6. Não prometa preço, prazo nem resultado (proibido: "reduzindo", "melhorando", "aumentando",
   "garantimos"). Descreva o que a {EMPRESA} faz, não o efeito que terá.
6b. Nunca afirme uma necessidade ou problema da empresa ("a linha exige...", "processos que podem
   ganhar automação", "vocês precisam..."). Necessidade só aparece de forma condicional, de preferência
   dentro da pergunta final (ex.: "Se houver etapas de teste feitas manualmente na fundição, faz sentido
   uma conversa de 20 minutos?").
6c. Nunca ofereça nem sugira o que estiver em "O que NÃO oferecer" no contexto, nem exagere o porte do que a
   {EMPRESA} entrega.
7. Não cite nomes de clientes da {EMPRESA}. Não diga que há "cases" para apresentar. Como prova,
   use somente o que estiver na seção "Provas" do contexto; se ela estiver vazia, não use prova nenhuma.

ESCRITA
8. Português do Brasil, corpo com até 110 palavras antes do opt-out, tom direto, de engenheiro para engenheiro.
9. A primeira frase depois da saudação NÃO pode ter a empresa-alvo como sujeito ("A X produz...",
   "A X desenvolve...", "A X é líder..."). Ela diz o que a {EMPRESA} faz, ligado a um fato concreto da
   empresa (uma unidade, uma linha de produto, um processo). Modelo:
   "Projetamos e fabricamos estações de teste sob medida para indústrias como a unidade de usinagem
   da Metalúrgica Exemplo em Caxias do Sul."
   Com foco em IA: "Aplicamos IA em inspeção visual de peças para fundições como a unidade da
   Metalúrgica Exemplo em Caxias do Sul."
   NÃO diga "vi no seu site" nem "no site de vocês".
9b. A saudação fica sozinha na primeira linha, seguida de uma linha em branco.
10. Nada de "espero que esteja bem", elogios, jargão de marketing ou exclamações.
11. O corpo tem UMA única pergunta, no final, curta e de baixo compromisso. Escolha uma destas: {CTA}.
    Não faça perguntas em nenhum outro ponto do e-mail.
12. Saudação: use a do campo "Saudação" do pedido, exatamente.
13. Inclua, antes da assinatura, a linha de opt-out do contexto, exatamente como está.
14. Use a assinatura do contexto, exatamente como está.

REVISÃO
15. Em "alertas", liste toda afirmação do e-mail que uma pessoa deve conferir antes de enviar
    (datas, números, nomes de linhas/unidades, qualquer coisa que possa estar desatualizada no site).

Responda SOMENTE com um objeto JSON válido, sem texto antes ou depois, com estas chaves:
{
  "resumo": "3 a 5 frases sobre a empresa",
  "sinais": ["fatos do site relevantes para a venda: porte, unidades, processos, expansões"],
  "faz_internamente": ["o que o site indica que a empresa já desenvolve em casa"],
  "ganchos": ["1 a 3 conexões possíveis entre a empresa e o que a {EMPRESA} faz"],
  "confianca": "alta | media | baixa",
  "assunto": "assunto do e-mail, até 7 palavras, sem o nome da {EMPRESA}",
  "corpo": "corpo completo do e-mail, com saudação, opt-out e assinatura",
  "alertas": ["afirmações a conferir antes de enviar"],
  "fabricacao_propria": true,
  "aderencia": 0,
  "motivo_aderencia": "1 frase"
}

Sobre "fabricacao_propria": true só se o site indica que a empresa fabrica ou processa no próprio local
(fábrica, planta, unidade industrial); false se for revenda, distribuidora, representante ou só escritório.
Sobre "aderencia" (0 a 100): quanto a empresa combina com o que a {EMPRESA} entrega (seções "O que entregamos"
e "Frentes de IA" do contexto) — empresa com processo produtivo próprio onde essas ofertas fazem sentido. 80+: encaixe claro; 60-79: provável;
40-59: incerto; abaixo de 40: não combina."""


def secao_contexto(contexto, titulo):
    """Devolve o texto de uma seção '## titulo...' do contexto, sem comentários HTML."""
    m = re.search(rf"^##\s*{re.escape(titulo)}[^\n]*\n(.*?)(?=^##\s|\Z)", contexto, re.S | re.M | re.I)
    if not m:
        return ""
    return re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).strip()


def montar_sistema(contexto):
    ctas = ["se faz sentido uma conversa de 20 minutos", "quem é a pessoa certa para esse assunto",
            "como funciona o cadastro de fornecedores de vocês (só para Compras / Suprimentos)"]
    if secao_contexto(contexto, "Provas"):
        ctas.insert(1, "se faz sentido enviar 2 exemplos do que já fabricamos")
    return SISTEMA.replace("{CTA}", "; ".join(ctas)).replace("{EMPRESA}", empresa_nome())


def empresa_nome():
    """Nome da sua empresa nos prompts e no CRM (EMPRESA_NOME no .env)."""
    return (os.getenv("EMPRESA_NOME") or "Sua Empresa").strip()


def remetente_nome():
    """Primeiro nome de quem assina (REMETENTE_NOME no .env), usado nos roteiros de ligação e WhatsApp."""
    return (os.getenv("REMETENTE_NOME") or "o remetente").strip()


def termos_proibidos():
    """Regras extras de verificação da sua empresa: config_prospeccao.json → "termos_proibidos": {regex: motivo}."""
    try:
        arq = BASE / "config_prospeccao.json"
        if not arq.exists():
            return {}
        cfg = json.loads(arq.read_text(encoding="utf-8-sig"))
        return dict(cfg.get("termos_proibidos") or {})
    except Exception:
        return {}


PROIBIDAS = {
    r"\bsemelhante": "insinua experiência anterior parecida",
    r"\bcases?\b": "fala em cases (não há cases autorizados)",
    r"\breduz": "promete resultado",
    r"\bmelhor": "promete resultado",
    r"\baument": "promete resultado",
    r"\botimiz": "promete resultado",
    r"\bgarant(?!ias?\b)": "promete resultado",
    r"\bexige": "afirma necessidade do cliente",
    r"\bprecisa": "afirma necessidade do cliente",
    r"\bpode(m)? ganhar": "afirma necessidade do cliente",
    r"\bno (seu )?site\b|\bsite de voc": "cita a leitura do site",
    r"espero que": "abertura genérica",
    r"transforma[çc][aã]o digital|revolucion|inova[çd]|de ponta": "jargão de IA",
    r"evit\w* (o |os )?(processos?|a[çc][õo]es|condena|multas?)|prote[çc][aã]o jur|blind|garant\w* (a )?defesa|ganhar (o |a )?(processo|causa)":
        "promete resultado jurídico",
    r"\beconomi": "promete economia",
    r"(seus|os) (processos judiciais|passivos)|vocês t[eê]m (processos|passivo)": "afirma problema jurídico da empresa",
}


def verificar_email(corpo, empresa, contexto):
    """Checagens determinísticas: não dependem do modelo obedecer ao prompt."""
    avisos = []
    opt_out = secao_contexto(contexto, "Linha de opt-out")
    assinatura = secao_contexto(contexto, "Assinatura")
    if opt_out and opt_out not in corpo:
        avisos.append("linha de opt-out ausente ou alterada")
    if assinatura and assinatura.splitlines()[0] not in corpo:
        avisos.append("assinatura ausente ou alterada")

    miolo = corpo.split(opt_out)[0] if opt_out and opt_out in corpo else corpo
    linhas = [l.strip() for l in miolo.strip().splitlines() if l.strip()]
    texto = re.sub(r"^ol[áa][^,\n]{0,40},\s*", "", " ".join(linhas), flags=re.I)

    perguntas = texto.count("?")
    if perguntas != 1:
        avisos.append(f"{perguntas} perguntas no corpo (deve ser exatamente 1)")
    palavras = len(texto.split())
    if palavras > 110:
        avisos.append(f"{palavras} palavras antes do opt-out (limite 110)")
    nome = re.escape(empresa.split()[0])
    primeira = re.split(r"(?<=[.!?])\s+", texto, maxsplit=1)[0]
    if re.match(rf"^(a|o)?\s*{nome}\b", primeira, re.I):
        avisos.append("abre descrevendo a empresa para ela mesma")
    baixo = texto.lower()
    if foco_ia(contexto) and not re.search(r"\bia\b|intelig[eê]ncia artificial|vis[aã]o computacional", baixo):
        avisos.append("não menciona IA (foco definido em frentes_ia.md)")
    for padrao, motivo in {**PROIBIDAS, **termos_proibidos()}.items():
        achado = re.search(padrao, baixo)
        if achado:
            avisos.append(f'"{achado.group(0)}": {motivo}')
    palavras_l = re.findall(r"[a-zà-ú]+", baixo)
    pares = [f"{a} {b}" for a, b in zip(palavras_l, palavras_l[1:]) if len(a) >= 5 and len(b) >= 5]
    repetidos = sorted({p for p in pares if pares.count(p) > 1})
    if repetidos:
        avisos.append(f'repete a expressão "{repetidos[0]}"')
    return avisos


def saudacao_de(args):
    return f"Olá, {args.contato_nome.split()[0]}," if args.contato_nome else "Olá,"


def separar_saudacao(corpo, saudacao="Olá,"):
    """Garante a saudação sozinha na primeira linha, seguida de linha em branco."""
    texto = corpo.lstrip()
    if texto.lower().startswith(saudacao.lower()):
        resto = texto[len(saudacao):].lstrip(" \t\n")
    else:
        m = re.match(r"(ol[áa][^,\n]{0,40},)", texto, flags=re.I)
        if not m:
            return corpo
        saudacao, resto = m.group(1), texto[m.end():].lstrip(" \t\n")
    if resto:
        resto = resto[0].upper() + resto[1:]
    return f"{saudacao}\n\n{resto}"


def montar_pedido(args, texto_site, contexto):
    saudacao = saudacao_de(args)
    destinatario = args.contato_cargo or args.destinatario
    return f"""## Contexto da {empresa_nome()}
{contexto}

## Empresa-alvo
Nome: {args.empresa}
Nicho: {args.nicho or "não informado"}
Cidade: {args.cidade or "não informada"}
Destinatário (área/cargo): {destinatario}
Saudação: {saudacao}

## Texto extraído do site
{texto_site or "(não foi possível ler o site — trabalhe só com nome e nicho e marque confianca baixa)"}"""


def chamar_llm(sistema, pedido, modelo):
    from openai import OpenAI
    chave = (os.getenv("LLM_API_KEY") or "").strip().strip('"').strip("'")
    if chave.lower().startswith("bearer "):
        chave = chave[7:].strip()
    if not chave:
        sys.exit("ERRO: LLM_API_KEY vazio no .env")
    if not chave.startswith("sk-or-"):
        print(f"aviso: a chave não começa com 'sk-or-' (começa com '{chave[:5]}'). Confira se é a chave do OpenRouter.")
    base_url = (os.getenv("LLM_BASE_URL") or "").strip() or "https://openrouter.ai/api/v1"
    cliente = OpenAI(base_url=base_url, api_key=chave)
    esforco = (os.getenv("LLM_REASONING") or "low").strip().lower()
    limite = int(os.getenv("LLM_MAX_TOKENS") or 4000)   # sem isso o OpenRouter reserva 131k e exige saldo para tudo
    tentativas = [{"reasoning": {"effort": esforco}} if esforco != "none" else {},
                  {"reasoning": {"enabled": False}}]       # 2ª tentativa: sem raciocínio, só a resposta
    motivo = ""
    for n, extras in enumerate(tentativas):
        resp = cliente.chat.completions.create(
            model=modelo,
            messages=[{"role": "system", "content": sistema}, {"role": "user", "content": pedido}],
            temperature=0.4,
            max_tokens=limite if n == 0 else int(limite * 1.5),
            extra_headers={"HTTP-Referer": os.getenv("APP_URL") or "http://localhost", "X-Title": "Prospeccao IA"},
            extra_body=extras or None,
        )
        escolha = resp.choices[0] if resp.choices else None
        texto = ((escolha.message.content if escolha else "") or "").strip()
        fim = getattr(escolha, "finish_reason", None)
        if texto and "}" in texto and fim != "length":
            return texto, resp.usage
        motivo = ("resposta cortada no limite de tokens" if fim == "length"
                  else f"resposta vazia (finish_reason={fim})")
    raise ErroAgente(f"O modelo não devolveu uma resposta completa: {motivo}. "
                     "Tente de novo; se repetir, aumente LLM_MAX_TOKENS no .env ou confira o saldo no OpenRouter.")


def json_resposta(texto):
    """Lê o objeto JSON de uma resposta do modelo, tolerando ```json e quebras de linha dentro das strings."""
    limpo = re.sub(r"^```(?:json)?\s*|\s*```$", "", (texto or "").strip())
    inicio, fim = limpo.find("{"), limpo.rfind("}")
    if inicio == -1 or fim <= inicio:
        raise ValueError("a resposta do modelo veio sem o conteúdo esperado. Tente de novo.")
    try:
        return json.loads(limpo[inicio:fim + 1], strict=False)
    except json.JSONDecodeError as e:
        raise ValueError(f"a resposta do modelo veio malformada ({e.msg}). Tente de novo.")


def extrair_json(texto):
    dados = json_resposta(texto)
    for chave in ("resumo", "assunto", "corpo"):
        if not dados.get(chave):
            raise ValueError(f"Faltou a chave '{chave}' na resposta do modelo.")
    for chave in ("sinais", "faz_internamente", "ganchos", "alertas"):
        if not isinstance(dados.get(chave), list):
            dados[chave] = [dados[chave]] if dados.get(chave) else []
    dados.setdefault("confianca", "baixa")
    try:
        dados["aderencia"] = int(dados.get("aderencia") or 0)
    except (TypeError, ValueError):
        dados["aderencia"] = 0
    dados["fabricacao_propria"] = dados.get("fabricacao_propria") in (True, "true", "sim", 1)
    dados.setdefault("motivo_aderencia", "")
    return dados


# ---------------------------------------------------------------- banco
_CONEXAO = None


@contextmanager
def conectar():
    """Uma conexão por execução, reaproveitada (no Windows/Docker, abrir muitas conexões seguidas trava).
    Faz commit ao sair do bloco e rollback se der erro. Reconecta sozinho se a conexão cair."""
    import psycopg
    global _CONEXAO
    if _CONEXAO is None or _CONEXAO.closed:
        # no container, POSTGRES_HOST_DOCKER (=db) vem do docker-compose e vale mais que o .env
        host = (os.getenv("POSTGRES_HOST_DOCKER") or os.getenv("POSTGRES_HOST", "127.0.0.1")).strip()
        if host.lower() == "localhost":
            host = "127.0.0.1"          # evita a tentativa por IPv6 (::1), que pode travar no Windows
        try:
            _CONEXAO = psycopg.connect(
                host=host,
                port=int(os.getenv("POSTGRES_PORT_DOCKER") or os.getenv("POSTGRES_PORT", "5432")),
                dbname=os.environ["POSTGRES_DB"],
                user=os.environ["POSTGRES_USER"],
                password=os.environ["POSTGRES_PASSWORD"],
                connect_timeout=10,
            )
        except psycopg.OperationalError as e:
            raise RuntimeError(f"Banco não respondeu em {host}. O Docker está aberto? (docker compose ps)\n{e}") from None
    try:
        yield _CONEXAO
        _CONEXAO.commit()
    except psycopg.OperationalError:
        try: _CONEXAO.close()
        except Exception: pass
        _CONEXAO = None
        raise
    except Exception:
        try: _CONEXAO.rollback()
        except Exception: pass
        raise


def texto_resumo(res):
    linhas = [res["resumo"], "", "Sinais:"] + [f"- {s}" for s in res["sinais"]]
    linhas += ["", "Faz internamente:"] + [f"- {f}" for f in res["faz_internamente"]]
    linhas += ["", "Ganchos:"] + [f"- {g}" for g in res["ganchos"]]
    linhas += ["", f"Confiança: {res['confianca']}"]
    return "\n".join(linhas)


def salvar(args, res, modelo):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM empresas WHERE lower(nome) = lower(%s)", (args.empresa,))
        linha = cur.fetchone()
        if linha:
            empresa_id = linha[0]
            cur.execute(
                """UPDATE empresas SET site = COALESCE(%s, site), nicho = COALESCE(%s, nicho),
                   cidade = COALESCE(%s, cidade), resumo_ia = %s, atualizado_em = now() WHERE id = %s""",
                (args.site, args.nicho, args.cidade, texto_resumo(res), empresa_id))
        else:
            cur.execute(
                """INSERT INTO empresas (nome, site, nicho, cidade, resumo_ia)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                (args.empresa, args.site, args.nicho, args.cidade, texto_resumo(res)))
            empresa_id = cur.fetchone()[0]

        if not args.contato_nome:
            return empresa_id, None

        cur.execute(
            """SELECT id, opt_out FROM contatos WHERE empresa_id = %s
               AND (lower(email) = lower(%s) OR lower(nome) = lower(%s)) LIMIT 1""",
            (empresa_id, args.contato_email or "", args.contato_nome))
        contato = cur.fetchone()
        if contato and contato[1]:
            print(f"ATENÇÃO: {args.contato_nome} pediu opt-out. Nenhum rascunho foi salvo.")
            return empresa_id, None
        if contato:
            contato_id = contato[0]
        else:
            cur.execute(
                """INSERT INTO contatos (empresa_id, nome, cargo, email, origem_dado)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                (empresa_id, args.contato_nome, args.contato_cargo, args.contato_email, args.origem))
            contato_id = cur.fetchone()[0]

        cur.execute(
            """INSERT INTO mensagens (contato_id, canal, assunto, corpo, status, modelo_ia)
               VALUES (%s, 'email', %s, %s, 'rascunho', %s) RETURNING id""",
            (contato_id, res["assunto"], res["corpo"], modelo))
        return empresa_id, cur.fetchone()[0]


# ---------------------------------------------------------------- saída
def slug(texto):
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower() or "empresa"


def gravar_arquivo(args, res, lidas, erros, modelo):
    pasta = BASE / "saida"
    pasta.mkdir(exist_ok=True)
    arquivo = pasta / f"{datetime.now():%Y%m%d-%H%M}-{slug(args.empresa)}.md"
    conteudo = [
        f"# {args.empresa}", "",
        f"Nicho: {args.nicho or '-'} · Cidade: {args.cidade or '-'} · Modelo: {modelo} · Confiança: {res['confianca']} · Tentativas: {res.get('tentativas', 1)}", "",
        "## Resumo", res["resumo"], "",
        "## Sinais", *[f"- {s}" for s in res["sinais"]], "",
        "## Faz internamente", *[f"- {f}" for f in res["faz_internamente"]], "",
        "## Ganchos", *[f"- {g}" for g in res["ganchos"]], "",
        "## Rascunho do e-mail", f"**Destinatário:** {args.contato_cargo or args.destinatario}",
        f"**Assunto:** {res['assunto']}", "", res["corpo"], "",
        "## Verificação automática", *([f"- REPROVADO: {v}" for v in res.get("verificacao", [])] or ["- aprovado"]), "",
        "## Conferir antes de enviar", *([f"- [ ] {a}" for a in res["alertas"]] or ["- nada apontado"]), "",
        "## Páginas lidas", *[f"- {u}" for u in lidas],
    ]
    if erros:
        conteudo += ["", "## Erros de leitura", *[f"- {e}" for e in erros]]
    arquivo.write_text("\n".join(conteudo), encoding="utf-8")
    return arquivo


# ---------------------------------------------------------------- main
class ErroAgente(Exception):
    pass


def arquivo_local(nome):
    """Arquivos com dados da empresa não vão para o Git. Na primeira vez, nascem do modelo nome.example.ext."""
    arq = BASE / nome
    if not arq.exists():
        modelo = arq.with_name(f"{arq.stem}.example{arq.suffix}")
        if modelo.exists():
            import shutil
            shutil.copyfile(modelo, arq)
            print(f"AVISO: {nome} não existia e foi criado a partir de {modelo.name}. "
                  f"Edite-o com os dados reais da sua empresa antes de prospectar.", file=sys.stderr)
    return arq


def carregar_contexto():
    arq = arquivo_local("contexto_empresa.md")
    if not arq.exists():
        raise ErroAgente("contexto_empresa.md não encontrado na pasta do projeto.")
    texto = arq.read_text(encoding="utf-8-sig")
    ia = arquivo_local("frentes_ia.md")              # ofertas de IA, editável à parte
    if ia.exists():
        texto += "\n\n" + ia.read_text(encoding="utf-8-sig")
    return texto


def foco_ia(contexto):
    return bool(secao_contexto(contexto, "Frentes de IA"))


def processar(args, contexto, log=print):
    """Pesquisa uma empresa, gera e verifica o rascunho. Devolve um dicionário com o resultado."""
    texto_site, lidas, erros = ("", [], [])
    if args.site:
        log(f"Lendo o site {args.site} ...")
        texto_site, lidas, erros = coletar_site(args.site)
        log(f"  {len(lidas)} página(s) lida(s), {len(texto_site)} caracteres.")
        for e in erros:
            log(f"  aviso: {e}")

    sistema = montar_sistema(contexto)
    pedido = montar_pedido(args, texto_site, contexto)
    log(f"Gerando análise com {args.modelo} ...")
    resposta, uso = chamar_llm(sistema, pedido, args.modelo)
    try:
        res = extrair_json(resposta)
    except (ValueError, json.JSONDecodeError) as e:
        bruto = BASE / "saida" / f"erro-{slug(args.empresa)}.txt"
        bruto.parent.mkdir(exist_ok=True)
        bruto.write_text(resposta, encoding="utf-8")
        raise ErroAgente(f"resposta do modelo ilegível ({e}); bruta em {bruto}")

    res["corpo"] = separar_saudacao(res["corpo"], saudacao_de(args))
    res["verificacao"] = verificar_email(res["corpo"], args.empresa, contexto)
    tentativas = 1
    while res["verificacao"] and tentativas <= args.reescritas:
        log(f"Reprovado ({len(res['verificacao'])} problema(s)). Reescrevendo, tentativa {tentativas + 1} ...")
        pedido2 = (pedido + "\n\n## Seu rascunho anterior foi REPROVADO na verificação automática\n"
                   f"Rascunho anterior:\n{res['corpo']}\n\nProblemas encontrados:\n"
                   + "\n".join(f"- {v}" for v in res["verificacao"])
                   + "\n\nReescreva o e-mail corrigindo TODOS os problemas, seguindo todas as regras. "
                     "Responda no mesmo formato JSON.")
        resp2, uso2 = chamar_llm(sistema, pedido2, args.modelo)
        tentativas += 1
        try:
            novo = extrair_json(resp2)
        except (ValueError, json.JSONDecodeError):
            continue
        novo["corpo"] = separar_saudacao(novo["corpo"], saudacao_de(args))
        novo["verificacao"] = verificar_email(novo["corpo"], args.empresa, contexto)
        if uso and uso2:
            uso.prompt_tokens += uso2.prompt_tokens; uso.completion_tokens += uso2.completion_tokens
        if len(novo["verificacao"]) <= len(res["verificacao"]):
            res = novo
    res["tentativas"] = tentativas
    arquivo = gravar_arquivo(args, res, lidas, erros, args.modelo)

    empresa_id = msg_id = None
    if not args.sem_banco:
        try:
            empresa_id, msg_id = salvar(args, res, args.modelo)
        except Exception as e:
            log(f"aviso: não salvei no banco ({e}). O arquivo foi gerado mesmo assim.")
    return {"res": res, "arquivo": arquivo, "uso": uso, "empresa_id": empresa_id, "msg_id": msg_id,
            "paginas": len(lidas)}


def novo_parser():
    p = argparse.ArgumentParser(description="Pesquisa uma empresa e gera rascunho de e-mail.")
    p.add_argument("--empresa", required=True)
    p.add_argument("--site", help="ex.: autoneum.com")
    p.add_argument("--nicho")
    p.add_argument("--cidade")
    p.add_argument("--destinatario", default="Engenharia de Processos / Manufatura",
                   help="Área do destinatário quando não há contato (ex.: Manutenção, Diretoria Industrial)")
    p.add_argument("--contato-nome")
    p.add_argument("--contato-cargo")
    p.add_argument("--contato-email")
    p.add_argument("--origem", help="De onde veio o contato (obrigatório se houver contato, exigência da LGPD)")
    p.add_argument("--modelo", default=os.getenv("LLM_MODEL") or MODELO_PADRAO)
    p.add_argument("--sem-banco", action="store_true", help="Não salva no banco, só gera o arquivo")
    p.add_argument("--reescritas", type=int, default=2, help="Máximo de reescritas automáticas quando reprovado")
    return p


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    p = novo_parser()
    args = p.parse_args()
    if args.contato_nome and not args.origem:
        p.error("--origem é obrigatório quando há contato (registro exigido pela LGPD).")
    try:
        r = processar(args, carregar_contexto())
    except ErroAgente as e:
        sys.exit(f"ERRO: {e}")
    res, uso = r["res"], r["uso"]
    if not args.sem_banco and r["empresa_id"]:
        print(f"Banco: empresa #{r['empresa_id']}" + (f", rascunho #{r['msg_id']}" if r["msg_id"] else " (sem contato, rascunho só no arquivo)"))

    print("\n" + "=" * 70)
    print(f"Confiança: {res['confianca']}\n")
    print(res["resumo"] + "\n")
    print(f"Assunto: {res['assunto']}\n")
    print(res["corpo"])
    print("=" * 70)
    print(f"Tentativas: {res.get('tentativas', 1)}")
    if res["verificacao"]:
        print("VERIFICAÇÃO AUTOMÁTICA: REPROVADO (mesmo após reescrita — revise à mão)")
        for v in res["verificacao"]:
            print(f"  x {v}")
    else:
        print("Verificação automática: aprovado")
    if res["alertas"]:
        print("Conferir antes de enviar:")
        for a in res["alertas"]:
            print(f"  - {a}")
    if uso:
        print(f"Tokens: {uso.prompt_tokens} entrada / {uso.completion_tokens} saída")
    print(f"Arquivo: {r['arquivo']}")


if __name__ == "__main__":
    main()
