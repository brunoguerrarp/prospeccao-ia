"""Extração de contatos e bloqueio de contatos inventados, com páginas simuladas (sem rede)."""
import agente_prospeccao as ag
import contatos as ct


def _cf(email, key=0x42):
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


SITES = {
    "https://metalurgicasoares.com.br": """<html><body><h1>Metalúrgica Soares</h1><p>Usinagem em Caxias do Sul - RS</p>
      <a href="/contato">Fale conosco</a> <a href="/seja-fornecedor">Seja um fornecedor</a>
      <footer>Fone: (54) 3222-1100 · <a href="https://wa.me/5554999887766">WhatsApp</a></footer></body></html>""",
    "https://metalurgicasoares.com.br/contato": """<html><body>
      <p>Comercial: <a href="mailto:comercial@metalurgicasoares.com.br">comercial@metalurgicasoares.com.br</a></p>
      <p>RH: rh@metalurgicasoares.com.br</p><p>Atendimento <a href="tel:+555432221101">54 3222-1101</a> ou 0800 600 1234</p>
      <p>NF-e: nfe@metalurgicasoares.com.br</p></body></html>""",
    "https://metalurgicasoares.com.br/seja-fornecedor": f"""<html><body><p>Envie para
      <a href="/cdn-cgi/l/email-protection" data-cfemail="{_cf('compras@metalurgicasoares.com.br')}">[email protected]</a></p></body></html>""",
}
EMP = {"cnpj": "12345678000199", "razao_social": "METALURGICA SOARES LTDA", "nome_fantasia": "",
       "municipio": "CAXIAS DO SUL", "uf": "RS", "email": "escritorio@gmail.com"}


def _baixar(url, timeout=15):
    u = url.rstrip("/").replace("://www.", "://")
    if u in SITES:
        return SITES[u]
    raise RuntimeError("404")


def _preparar(monkeypatch, resposta_web=("", [])):
    monkeypatch.setattr(ag, "baixar", _baixar)
    monkeypatch.setattr(ct, "_llm_web", lambda pergunta, modelo: resposta_web)


def test_acha_site_e_prioriza_compras(monkeypatch):
    _preparar(monkeypatch)
    url, html, via, nivel, dw, pw = ct.achar_site(EMP, None, True, lambda m: None)
    assert url == "https://metalurgicasoares.com.br" and nivel == 2
    info = ct.coletar_contatos(url, html, dw, pw, log=lambda m: None)
    assert info["email_compras"] == "compras@metalurgicasoares.com.br"      # decodificado do Cloudflare
    assert info["email_preferido"] == info["email_compras"]
    assert "(54) 99988-7766" in info["whatsapp"]
    assert "0800 600 1234" in info["telefones"]
    todos = str(info["emails"])
    assert "rh@" not in todos and "nfe@" not in todos


def test_rejeita_contatos_inventados(monkeypatch):
    _preparar(monkeypatch)
    inventado = {"telefones": ["(54) 3000-9999"], "emails": ["diretoria@metalurgicasoares.com.br"],
                 "email_compras": "suprimentos@metalurgicasoares.com.br", "whatsapp": ["54 98888-0000"]}
    u = "https://metalurgicasoares.com.br"
    info = ct.coletar_contatos(u, SITES[u], inventado, [], log=lambda m: None)
    texto = str(info)
    assert "suprimentos@" not in texto and "diretoria@" not in texto
    assert "3000-9999" not in texto and "98888" not in texto


def test_nao_aceita_site_inventado_nem_diretorio(monkeypatch):
    _preparar(monkeypatch, ('{"site": "https://inventado-xyz.com.br"}', ["https://cnpj.biz/123"]))
    r = ct.achar_site({"cnpj": "1", "razao_social": "FUNDICAO FANTASMA LTDA", "municipio": "Ijui"}, None, True,
                      lambda m: None)
    assert r[0] is None
