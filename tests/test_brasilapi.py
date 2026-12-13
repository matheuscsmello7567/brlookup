"""The BrasilAPI adapter, driven by httpx.MockTransport: no request leaves the machine."""

from __future__ import annotations

import gzip
import json
from collections.abc import AsyncIterator, Callable
from datetime import date

import httpx
import pytest

from brlookup.brasilapi import MAX_BODY_BYTES, BrasilApiClient
from brlookup.errors import (
    NotFoundError,
    UpstreamBadPayloadError,
    UpstreamRateLimitedError,
    UpstreamRejectedError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from brlookup.identifiers import Cep, Cnpj
from brlookup.models import Company
from tests.conftest import ALPHANUMERIC_CNPJ, CEP, NUMERIC_CNPJ, address_payload, company_payload

pytestmark = pytest.mark.anyio

BASE = "https://brasilapi.test/api"
Handler = Callable[[httpx.Request], httpx.Response]


def client_with(handler: Handler) -> BrasilApiClient:
    return BrasilApiClient(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )


async def test_company_is_fetched_from_the_fixed_path_and_normalized() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=company_payload(ALPHANUMERIC_CNPJ))

    company = await client_with(handler).company(Cnpj(ALPHANUMERIC_CNPJ))

    assert str(seen[0].url) == f"{BASE}/cnpj/v1/{ALPHANUMERIC_CNPJ}"
    assert company.cnpj == ALPHANUMERIC_CNPJ
    assert company.legal_name == "EMPRESA EXEMPLO LTDA"
    assert company.trade_name is None  # BrasilAPI sends "" for "no trade name"
    assert company.opened_on == date(2015, 3, 2)
    assert company.main_activity is not None
    assert company.main_activity.code == "6201501"
    assert company.address.street == "RUA DAS FLORES"
    assert company.address.complement is None
    assert company.headquarters is True
    dumped = company.model_dump_json()
    assert "PESSOA FICTICIA" not in dumped
    assert "example.com" not in dumped


async def test_company_without_optional_fields() -> None:
    payload = {"cnpj": NUMERIC_CNPJ, "razao_social": "X", "data_inicio_atividade": ""}

    company = await client_with(lambda _: httpx.Response(200, json=payload)).company(
        Cnpj(NUMERIC_CNPJ)
    )

    assert company.opened_on is None
    assert company.main_activity is None
    assert company.headquarters is None
    assert company.address.street is None


async def test_address_is_fetched_and_normalized() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=address_payload())

    address = await client_with(handler).address(Cep(CEP))

    assert str(seen[0].url) == f"{BASE}/cep/v2/{CEP}"
    assert address.cep == CEP
    assert address.city == "São Paulo"
    assert address.district == "Sé"
    assert address.ibge_city_code == "3550308"
    assert address.latitude == pytest.approx(-23.5475)
    assert address.longitude == pytest.approx(-46.63611)


async def test_address_without_location_or_ibge() -> None:
    payload = address_payload()
    payload["location"] = {"type": "Point", "coordinates": {}}
    del payload["ibge"]

    address = await client_with(lambda _: httpx.Response(200, json=payload)).address(Cep(CEP))

    assert address.latitude is None
    assert address.longitude is None
    assert address.ibge_city_code is None


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(404, json={"message": "não encontrado"}), NotFoundError),
        (httpx.Response(400, json={"message": "inválido"}), UpstreamRejectedError),
        (httpx.Response(500, text="boom"), UpstreamUnavailableError),
        (httpx.Response(503), UpstreamUnavailableError),
        (
            httpx.Response(301, headers={"Location": "http://169.254.169.254/"}),
            UpstreamUnavailableError,
        ),
        (httpx.Response(200, text="<html>not json</html>"), UpstreamBadPayloadError),
        (httpx.Response(200, json={"unexpected": True}), UpstreamBadPayloadError),
        (httpx.Response(200, json=["a", "list"]), UpstreamBadPayloadError),
    ],
)
async def test_upstream_failures_become_domain_errors(
    response: httpx.Response, error: type[Exception]
) -> None:
    with pytest.raises(error):
        await client_with(lambda _: response).company(Cnpj(NUMERIC_CNPJ))


async def test_redirects_are_never_followed() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/"})

    with pytest.raises(UpstreamUnavailableError):
        await client_with(handler).address(Cep(CEP))
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ({"Retry-After": "30"}, 30),
        ({}, 60),
        ({"Retry-After": "soon"}, 60),
        ({"Retry-After": "999999"}, 3600),
        ({"Retry-After": "0"}, 1),
        ({"Retry-After": "-5"}, 60),
        ({"Retry-After": "1e3"}, 60),
    ],
)
async def test_rate_limit_carries_a_bounded_retry_after(
    header: dict[str, str], expected: int
) -> None:
    with pytest.raises(UpstreamRateLimitedError) as info:
        await client_with(lambda _: httpx.Response(429, headers=header)).address(Cep(CEP))
    assert info.value.retry_after == expected


async def test_timeout_is_reported_as_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(UpstreamTimeoutError):
        await client_with(handler).address(Cep(CEP))


async def test_connection_error_is_reported_as_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(UpstreamUnavailableError):
        await client_with(handler).address(Cep(CEP))


async def test_oversized_body_is_refused_even_if_it_is_a_valid_answer() -> None:
    payload = address_payload()
    payload["padding"] = "x" * MAX_BODY_BYTES  # ignored field: valid without the limit
    raw = json.dumps(payload).encode()

    class Chunked(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for start in range(0, len(raw), 4096):
                yield raw[start : start + 4096]

    with pytest.raises(UpstreamBadPayloadError):
        await client_with(lambda _: httpx.Response(200, stream=Chunked())).address(Cep(CEP))


async def test_body_just_under_the_limit_is_accepted() -> None:
    payload = address_payload()
    payload["padding"] = "x" * (MAX_BODY_BYTES - 1024)

    address = await client_with(lambda _: httpx.Response(200, json=payload)).address(Cep(CEP))
    assert address.cep == CEP


async def test_aclose_closes_the_http_client() -> None:
    http = httpx.AsyncClient(
        base_url=BASE, transport=httpx.MockTransport(lambda _: httpx.Response(200))
    )
    await BrasilApiClient(http).aclose()
    assert http.is_closed


async def test_upstream_429_is_respected_without_calling_again() -> None:
    """Hammering BrasilAPI during its own Retry-After only makes the block longer."""
    calls: list[int] = []
    now = [0.0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "60"})

    http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    client = BrasilApiClient(http, clock=lambda: now[0])
    for _ in range(20):
        with pytest.raises(UpstreamRateLimitedError):
            await client.address(Cep(CEP))
    now[0] = 45.5
    with pytest.raises(UpstreamRateLimitedError) as info:
        await client.company(Cnpj(NUMERIC_CNPJ))
    assert info.value.retry_after == 15
    assert len(calls) == 1

    now[0] = 60
    with pytest.raises(UpstreamRateLimitedError):
        await client.address(Cep(CEP))
    assert len(calls) == 2


async def test_compressed_bodies_are_never_requested() -> None:
    """A gzip bomb inflates before the size check, so ask for identity encoding."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=address_payload())

    await client_with(handler).address(Cep(CEP))
    assert seen[0].headers["Accept-Encoding"] == "identity"


async def test_compressed_body_sent_anyway_is_refused_before_inflating() -> None:
    bomb = gzip.compress(b"0" * (8 * MAX_BODY_BYTES))
    response = httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=bomb)

    with pytest.raises(UpstreamBadPayloadError):
        await client_with(lambda _: response).address(Cep(CEP))


async def test_mei_owner_cpf_is_stripped_from_the_legal_name() -> None:
    """MEI legal names end with the owner's CPF: personal data we do not pass on."""
    payload = company_payload()
    payload["razao_social"] = "FULANO DE TAL 12345678909"

    company = await client_with(lambda _: httpx.Response(200, json=payload)).company(
        Cnpj(NUMERIC_CNPJ)
    )

    assert company.legal_name == "FULANO DE TAL"


async def _company_from(payload: dict[str, object]) -> Company:
    return await client_with(lambda _: httpx.Response(200, json=payload)).company(
        Cnpj(NUMERIC_CNPJ)
    )


CPF_SHAPES = [
    "JOAO DA SILVA 52998224725",
    "JOAO DA SILVA-52998224725",
    "JOAO DA SILVA 52998224725 ME",
    "JOAO DA SILVA (52998224725)",
    "JOAO DA SILVA 529 982 247 25",
    "JOAO DA SILVA 529.982.247/25",
    "JOAO DA SILVA CPF 52998224725.",
    "52998224725 JOAO DA SILVA",
    "JOAO DA SILVA 529.982.247-25",
]


@pytest.mark.parametrize("name", CPF_SHAPES)
async def test_cpf_is_removed_anywhere_in_names(name: str) -> None:
    payload = company_payload() | {"razao_social": name, "nome_fantasia": name}
    company = await _company_from(payload)
    digits = "".join(c for c in company.model_dump_json() if c.isdigit())
    assert "52998224725" not in digits
    # Only the CPF and the punctuation around it go; other words stay.
    assert company.legal_name in {"JOAO DA SILVA", "JOAO DA SILVA ME"}
    assert company.trade_name is None


async def test_name_made_only_of_a_cpf_falls_back_to_the_cnpj() -> None:
    company = await _company_from(company_payload() | {"razao_social": "529.982.247-25"})
    assert company.legal_name == NUMERIC_CNPJ


async def test_names_without_a_cpf_are_kept_as_they_are() -> None:
    payload = company_payload() | {"razao_social": "LOJA 123 LTDA", "nome_fantasia": "LOJA 123"}
    company = await _company_from(payload)
    assert (company.legal_name, company.trade_name) == ("LOJA 123 LTDA", "LOJA 123")


@pytest.mark.parametrize(
    "extra",
    [{"codigo_natureza_juridica": n} for n in (2135, 4014, 4081, 4090, 4120)]
    + [{"opcao_pelo_mei": True}],
)
async def test_natural_person_hides_street_number_and_complement(
    extra: dict[str, object],
) -> None:
    payload = company_payload() | {"complemento": "APTO 12"} | extra
    company = await _company_from(payload)
    address = company.address
    assert (address.street, address.number, address.complement) == (None, None, None)
    assert (address.city, address.state, address.cep) == ("SAO PAULO", "SP", "01001000")


async def test_company_keeps_its_street() -> None:
    payload = company_payload() | {"codigo_natureza_juridica": 2062, "opcao_pelo_mei": False}
    company = await _company_from(payload)
    assert (company.address.street, company.address.number) == ("RUA DAS FLORES", "100")
