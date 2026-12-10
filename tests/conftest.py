"""Shared fixtures. Every payload here is synthetic: no real company or person."""

from __future__ import annotations

import os
from typing import Any

import pytest

# A valid numeric CNPJ and a valid alphanumeric one (2026 Receita Federal format).
NUMERIC_CNPJ = "11222333000181"
ALPHANUMERIC_CNPJ = "12ABC34501DE35"
CEP = "01001000"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A BRLOOKUP_* variable on the developer's machine must not change the tests."""
    for name in list(os.environ):
        if name.upper().startswith("BRLOOKUP_"):
            monkeypatch.delenv(name)


def company_payload(cnpj: str = NUMERIC_CNPJ) -> dict[str, Any]:
    """Shape of BrasilAPI's /cnpj/v1 answer, trimmed, with made-up values."""
    return {
        "cnpj": cnpj,
        "razao_social": "EMPRESA EXEMPLO LTDA",
        "nome_fantasia": "",
        "descricao_situacao_cadastral": "ATIVA",
        "data_inicio_atividade": "2015-03-02",
        "natureza_juridica": "Sociedade Empresaria Limitada",
        "porte": "MICRO EMPRESA",
        "cnae_fiscal": 6201501,
        "cnae_fiscal_descricao": "Desenvolvimento de programas de computador sob encomenda",
        "descricao_tipo_de_logradouro": "RUA",
        "logradouro": "DAS FLORES",
        "numero": "100",
        "complemento": "",
        "bairro": "CENTRO",
        "municipio": "SAO PAULO",
        "uf": "SP",
        "cep": "01001000",
        "identificador_matriz_filial": 1,
        # Partners are personal data: the API must never pass them on.
        "qsa": [{"nome_socio": "PESSOA FICTICIA", "cnpj_cpf_do_socio": "***000000**"}],
        "email": "contato@example.com",
    }


def address_payload(cep: str = CEP) -> dict[str, Any]:
    """Shape of BrasilAPI's /cep/v2 answer, with made-up values."""
    return {
        "cep": cep,
        "state": "SP",
        "city": "São Paulo",
        "neighborhood": "Sé",
        "street": "Praça Exemplo",
        "service": "open-cep",
        "ibge": {"city": "3550308", "state": "35"},
        "location": {
            "type": "Point",
            "coordinates": {"longitude": "-46.63611", "latitude": "-23.5475"},
        },
    }
