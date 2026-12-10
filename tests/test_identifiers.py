from __future__ import annotations

import pytest

from brlookup.errors import InvalidInputError
from brlookup.identifiers import parse_cep, parse_cnpj
from tests.conftest import ALPHANUMERIC_CNPJ, NUMERIC_CNPJ


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (NUMERIC_CNPJ, NUMERIC_CNPJ),
        ("11.222.333/0001-81", NUMERIC_CNPJ),
        (ALPHANUMERIC_CNPJ, ALPHANUMERIC_CNPJ),
        ("12.abc.345/01de-35", ALPHANUMERIC_CNPJ),
    ],
)
def test_parse_cnpj_normalizes(raw: str, expected: str) -> None:
    assert parse_cnpj(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "11222333000182",
        "00000000000000",
        "1122233300018",
        "x" * 5000,
        "11/222",
        "\uff11\uff11222333000181",
    ],
)
def test_parse_cnpj_rejects(raw: str) -> None:
    with pytest.raises(InvalidInputError) as info:
        parse_cnpj(raw)
    assert info.value.code == "invalid_cnpj"
    # A fixed text: the rejected value is never echoed back (it may land in logs).
    assert info.value.message == "CNPJ inválido."


@pytest.mark.parametrize(
    ("raw", "expected"), [("01001000", "01001000"), ("01001-000", "01001000")]
)
def test_parse_cep_normalizes(raw: str, expected: str) -> None:
    assert parse_cep(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "0100100", "010010000", "01001_000", "abcdefgh", "\uff101001000", "01001-000 "]
)
def test_parse_cep_rejects(raw: str) -> None:
    with pytest.raises(InvalidInputError) as info:
        parse_cep(raw)
    assert info.value.code == "invalid_cep"
