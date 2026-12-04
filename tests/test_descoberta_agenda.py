"""Filtros da descoberta e cálculo da agenda."""
import json
from datetime import datetime

import pytest

import agendador
import descoberta as dc
from conftest import RAIZ

CFG = json.loads((RAIZ / "config_prospeccao.example.json").read_text(encoding="utf-8"))


def test_filtro_cnae_e_cidade():
    c = dc.filtrar(CFG, cnaes=["2451-2/00", "2539001"], cidades=["Caxias do Sul", "Não-Me-Toque"], rotulo="Usinagem")
    assert c["nichos"] == {"Fundição": ["2451200"], "Usinagem": ["2539001"]}
    assert c["cidades"] == ["CAXIAS DO SUL", "NAO-ME-TOQUE"] and c["so_cidades"]


def test_filtro_invalido():
    with pytest.raises(ValueError):
        dc.filtrar(CFG, cnaes=["12345"])
    with pytest.raises(ValueError):
        dc.filtrar(CFG, nichos=["Inexistente"])


def test_descoberta_por_cidade_pagina(monkeypatch):
    def falso(cnae, uf, municipio=None, debug=False, pagina=1):
        ini = (pagina - 1) * 20
        return [{"cnpj": f"{i:014d}", "razao_social": "X", "nome_fantasia": "", "municipio": municipio}
                for i in range(ini, min(ini + 20, 45))], 45
    monkeypatch.setattr(dc, "buscar_casa", falso)
    monkeypatch.setattr(dc.time, "sleep", lambda s: None)
    c = dc.filtrar(CFG, cnaes=["2539001"], cidades=["Caxias do Sul"])
    assert len(dc.descobrir(c, log=lambda m: None)) == 45


def test_agenda_dias_uteis():
    c = {"ativa": True, "horarios": [(2, 0), (13, 30)], "dias": {0, 1, 2, 3, 4}, "comando": "status"}
    assert agendador.proxima(c, datetime(2026, 12, 3, 10, 0)) == datetime(2026, 12, 3, 13, 30)   # quinta
    assert agendador.proxima(c, datetime(2026, 12, 4, 14, 0)) == datetime(2026, 12, 7, 2, 0)     # sexta -> segunda
