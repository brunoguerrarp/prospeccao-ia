"""Regras que reprovam o rascunho de e-mail."""
import agente_prospeccao as ag
from conftest import contexto_exemplo

CTX = contexto_exemplo()
OPT = ag.secao_contexto(CTX, "Linha de opt-out")
ASS = ag.secao_contexto(CTX, "Assinatura")


def _email(texto):
    return f"Olá,\n\n{texto}\n\n{OPT}\n\n{ASS}"


BOM = ("Aplicamos IA para registrar cada inspeção com foto, data e resultado, formando histórico para reclamações "
       "de garantia em fábricas como a Soares em Caxias do Sul. Se hoje isso depende de planilha, faz sentido uma "
       "conversa de 20 minutos?")


def test_email_bom_passa():
    assert ag.verificar_email(_email(BOM), "Metalurgica Soares", CTX) == []


def test_reprova_sem_ia():
    t = BOM.replace("Aplicamos IA para registrar", "Registramos")
    assert any("IA" in a for a in ag.verificar_email(_email(t), "Metalurgica Soares", CTX))


def test_reprova_promessas():
    for frase in ("evitar processos trabalhistas", "gerar economia", "garantimos o registro"):
        t = BOM.replace("formando histórico", f"para {frase}, formando histórico")
        assert ag.verificar_email(_email(t), "Metalurgica Soares", CTX), frase


def test_termos_proibidos_da_config(monkeypatch):
    monkeypatch.setattr(ag, "termos_proibidos", lambda: {r"\bgarantia\b": "assunto reservado a parceiro"})
    assert any("parceiro" in a for a in ag.verificar_email(_email(BOM), "Metalurgica Soares", CTX))


def test_nome_da_empresa_no_prompt(monkeypatch):
    monkeypatch.setenv("EMPRESA_NOME", "Fabrica Teste")
    sistema = ag.montar_sistema(CTX)
    assert "Fabrica Teste" in sistema and "{EMPRESA}" not in sistema


def test_le_json_tolerante():
    assert ag.json_resposta('```json\n{"a": "linha1\nlinha2"}\n```') == {"a": "linha1\nlinha2"}
