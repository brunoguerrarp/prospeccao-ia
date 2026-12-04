"""
Próximo passo sugerido e modelos de primeiro contato por canal.

- sugerir(): escolhe o canal por REGRAS (previsível, explicável). A IA não decide o canal.
- gerar(): a IA escreve o modelo do canal escolhido (e-mail, ligação, WhatsApp, LinkedIn).
  E-mail segue as regras completas do agente e vai para a Fila de revisão.
Nada é enviado automaticamente: WhatsApp e LinkedIn abrem com o texto pronto e você envia à mão.
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone

import agente_prospeccao as ag

CANAIS = {"email": "E-mail", "ligacao": "Ligação", "whatsapp": "WhatsApp", "linkedin": "LinkedIn"}
GENERICOS = ("contato institucional", "compras", "")


def _decisor(contatos):
    return next((c for c in contatos if not c.get("opt_out") and c.get("email")
                 and (c.get("nome") or "").strip().lower() not in GENERICOS), None)


def _fones(e):
    t = [x.strip() for x in (e.get("telefones") or "").split(";") if x.strip()]
    if not t and e.get("telefone"):
        t = [e["telefone"]]
    return t


def sugerir(e, contatos, msgs, abordagens):
    """Devolve dict: canal, titulo, motivo, contato (texto), contato_id."""
    ativos = [c for c in contatos if not c.get("opt_out")]
    if contatos and not ativos:
        return {"canal": None, "titulo": "Não contatar", "motivo": "Todos os contatos pediram opt-out."}
    if any(m["status"] == "respondido" for m in msgs) or any(a["status"] == "respondeu" for a in abordagens):
        return {"canal": None, "titulo": "Conversa aberta",
                "motivo": "Já houve resposta. Continue pelo canal em que ela veio e registre o andamento."}

    agora = datetime.now(timezone.utc)
    enviados = [m for m in msgs if m["status"] == "enviado" and m.get("enviado_em")]
    fones, decisor = _fones(e), _decisor(ativos)
    compras = next((c for c in ativos if (c.get("email") or "").lower() == (e.get("email_compras") or "").lower()
                    and e.get("email_compras")), None)
    geral = next((c for c in ativos if c.get("email")), None)

    # seguimento: e-mail sem resposta há 5+ dias úteis -> ligar
    if enviados:
        ultimo = max(m["enviado_em"] for m in enviados)
        if ultimo.tzinfo is None: ultimo = ultimo.replace(tzinfo=timezone.utc)
        if agora - ultimo >= timedelta(days=7) and fones:
            return {"canal": "ligacao", "titulo": "Ligar para dar seguimento",
                    "motivo": f"E-mail enviado em {ultimo:%d/%m} sem resposta. Uma ligação curta "
                              "confirma se chegou à pessoa certa.", "contato": fones[0]}
        return {"canal": None, "titulo": "Aguardar resposta",
                "motivo": f"E-mail enviado em {ultimo:%d/%m}. Espere 7 dias antes do seguimento."}

    if e.get("prioridade") == "A" and not decisor and fones:
        return {"canal": "ligacao", "titulo": "Ligar e pedir o nome do responsável",
                "motivo": "Empresa grande: e-mail genérico costuma parar na triagem. Peça na recepção o nome "
                          "de quem cuida de Engenharia ou Manutenção e mande o e-mail para essa pessoa.",
                "contato": fones[0]}
    if decisor:
        return {"canal": "email", "titulo": f"E-mail para {decisor['nome']}",
                "motivo": "Há um decisor cadastrado: fale direto com ele.", "contato": decisor["email"],
                "contato_id": decisor["id"]}
    if compras:
        return {"canal": "email", "titulo": "E-mail para Compras",
                "motivo": "Compras publicou e-mail próprio. Entre pelo cadastro de fornecedores e peça "
                          "o direcionamento para a engenharia.", "contato": compras["email"], "contato_id": compras["id"]}
    if geral:
        return {"canal": "email", "titulo": "E-mail para o contato geral",
                "motivo": "Só há e-mail geral: pergunte quem é a pessoa certa para o assunto.",
                "contato": geral["email"], "contato_id": geral["id"]}
    if fones:
        return {"canal": "ligacao", "titulo": "Ligar", "motivo": "Sem e-mail publicado. Ligue e peça o contato "
                "de Engenharia ou Compras.", "contato": fones[0]}
    if e.get("whatsapp"):
        return {"canal": "whatsapp", "titulo": "WhatsApp comercial (manual)",
                "motivo": "Único canal publicado. Uma mensagem curta, uma vez, sem insistir.",
                "contato": e["whatsapp"].split(";")[0].strip()}
    return {"canal": "linkedin", "titulo": "Procurar o decisor no LinkedIn",
            "motivo": "Nenhum contato publicado. Rode 'Buscar contatos' ou procure à mão quem cuida da "
                      "engenharia e registre em '+ Adicionar decisor' com a origem."}


# ------------------------------------------------------------------ geração
REGRAS = """Você escreve o primeiro contato comercial da {EMPRESA} com uma indústria. Regras:
- Use só fatos do resumo da empresa e do contexto da {EMPRESA}. Não invente números, clientes, problemas nem cases.
- Não prometa resultado, preço ou prazo (nada de "reduzir", "aumentar", "garantir").
- Necessidade da empresa só de forma condicional ("se houver...").
- Sem elogios, sem "espero que esteja bem", sem jargão, sem exclamações.
- Português do Brasil, direto, de engenheiro para engenheiro.
- Ofereça só o que está em "O que entregamos" e nunca o que está em "O que NÃO oferecer" no contexto.
- Se o contexto tiver "Frentes de IA": a oferta principal é IA aplicada. Escolha UMA frente pela seção
  "IA por destinatário", ligue-a a um processo real da empresa e diga a tarefa concreta que a IA faz.
  Diga "IA" ou "inteligência artificial" com todas as letras. Equipamento só como complemento.
  Proibido: "transformação digital", "revolucionar", "inovador", "de ponta".
- Não ofereça o que estiver em "O que NÃO oferecer" no contexto."""

FORMATOS = {
    "ligacao": """CANAL: ligação telefônica (roteiro para {REMETENTE} falar, não para ler palavra por palavra).
Objetivo: chegar à pessoa certa (Engenharia/Manutenção/Compras) ou conseguir nome e e-mail dela.
Estrutura em tópicos curtos:
1. Abertura (1 frase: {REMETENTE}, {EMPRESA}, o que faz).
2. Motivo do contato (1 frase: a frente de IA ligada a um fato concreto da empresa).
3. Pedido (quem cuida disso? qual o e-mail?).
4. Se disserem "manda por e-mail": resposta curta pedindo o nome do destinatário.
5. Se disserem "não temos interesse": agradecer e encerrar, sem insistir.
Até 130 palavras no total. Coloque o roteiro em "texto" com quebras de linha.""",
    "whatsapp": """CANAL: WhatsApp comercial publicado pela empresa, mensagem única e manual.
Até 60 palavras. Identifique-se ({REMETENTE}, {EMPRESA}), diga em 1 frase o que a {EMPRESA} faz ligado a um fato da empresa,
faça UMA pergunta curta (quem é a pessoa certa ou se pode mandar e-mail). Última linha:
"Se não for o canal certo, me avise que não envio mais." Sem links, sem emojis, sem áudio.""",
    "linkedin": """CANAL: LinkedIn (envio manual por {REMETENTE}).
Em "texto": nota de convite com no máximo 280 caracteres, sem vender, citando o setor/processo da empresa.
Em "texto2": mensagem para depois que aceitar, até 80 palavras, com UMA pergunta de baixo compromisso.""",
}


def _json(txt):
    return ag.json_resposta(txt)


def _sobre(e):
    return (f"Nome: {e['nome']}\nRazão social: {e.get('razao_social') or '-'}\nNicho: {e.get('nicho') or '-'}\n"
            f"Cidade: {e.get('cidade') or '-'}/{e.get('uf') or 'RS'}\nSite: {e.get('site') or '-'}\n"
            f"Análise: {e.get('motivo') or '-'}\n\nResumo do site:\n{e.get('resumo_ia') or '(sem resumo: seja genérico e prudente)'}")


def gerar(canal, e, contato=None, instrucao=""):
    """Devolve dict: assunto, texto, texto2, observacao."""
    ctx = ag.carregar_contexto()
    modelo = os.getenv("LLM_MODEL") or ag.MODELO_PADRAO
    if canal == "email":
        cargo = (contato or {}).get("cargo") or "Engenharia de Processos / Manufatura"
        nome = (contato or {}).get("nome") or ""
        saud = f"Olá, {nome.split()[0]}," if nome and nome.lower() not in GENERICOS else "Olá,"
        pedido = (f"## Contexto da {ag.empresa_nome()}\n{ctx}\n\n## Empresa-alvo\n{_sobre(e)}\n\nDestinatário (área/cargo): {cargo}\n"
                  f"Saudação: {saud}\n\n## Pedido do usuário\n{instrucao or '-'}\n\n"
                  "Escreva o e-mail de primeiro contato seguindo TODAS as regras. Responda no formato JSON definido.")
        resp, _ = ag.chamar_llm(ag.montar_sistema(ctx), pedido, modelo)
        d = _json(resp)
        corpo = ag.separar_saudacao((d.get("corpo") or "").strip(), saud)
        return {"assunto": (d.get("assunto") or "").strip(), "texto": corpo, "texto2": "",
                "observacao": "; ".join(d.get("alertas") or [])}
    if canal not in FORMATOS:
        raise ValueError("canal inválido")
    sistema = (REGRAS + "\n\n" + FORMATOS[canal]).replace("{EMPRESA}", ag.empresa_nome()).replace(
        "{REMETENTE}", ag.remetente_nome()) + """

Responda SOMENTE JSON: {"texto": "...", "texto2": "", "observacao": "o que conferir antes de usar"}"""
    pedido = (f"## Contexto da {ag.empresa_nome()}\n{ctx}\n\n## Empresa-alvo\n{_sobre(e)}\n\n"
              f"## Contato\n{(contato or {}).get('nome') or 'sem nome'} — {(contato or {}).get('cargo') or 'área não definida'}\n\n"
              f"## Pedido do usuário\n{instrucao or '-'}")
    resp, _ = ag.chamar_llm(sistema, pedido, modelo)
    d = _json(resp)
    return {"assunto": "", "texto": (d.get("texto") or "").strip(), "texto2": (d.get("texto2") or "").strip(),
            "observacao": (d.get("observacao") or "").strip()}
