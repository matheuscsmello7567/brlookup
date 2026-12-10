"""BrasilAPI adapter: the only module that speaks HTTP to the outside world.

SSRF guards: the host comes from configuration only, redirects are never
followed, and the path is built from a ``Cnpj``/``Cep`` that already passed
validation (``[0-9A-Z]`` only). The body is read in chunks up to a hard limit.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable
from datetime import date
from typing import Annotated, Any

import httpx
from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError

from .errors import (
    NotFoundError,
    UpstreamBadPayloadError,
    UpstreamRateLimitedError,
    UpstreamRejectedError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from .identifiers import Cep, Cnpj
from .models import Activity, Address, Company, CompanyAddress

#: A company answer is ~10 KB; anything this large is not a real answer.
MAX_BODY_BYTES = 512 * 1024
DEFAULT_RETRY_AFTER = 60
#: A MEI's legal name is the owner's name followed by the owner's CPF.
_TRAILING_CPF = re.compile(r"\s+[0-9]{11}$")
MAX_RETRY_AFTER = 3600


def _blank_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value


Text = Annotated[str | None, BeforeValidator(_blank_to_none)]


class _Upstream(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _UpstreamCompany(_Upstream):
    cnpj: str
    razao_social: str
    nome_fantasia: Text = None
    descricao_situacao_cadastral: Text = None
    data_inicio_atividade: Annotated[date | None, BeforeValidator(_blank_to_none)] = None
    natureza_juridica: Text = None
    porte: Text = None
    cnae_fiscal: int | None = None
    cnae_fiscal_descricao: Text = None
    descricao_tipo_de_logradouro: Text = None
    logradouro: Text = None
    numero: Text = None
    complemento: Text = None
    bairro: Text = None
    municipio: Text = None
    uf: Text = None
    cep: Text = None
    identificador_matriz_filial: int | None = None

    def to_company(self) -> Company:
        street = " ".join(p for p in (self.descricao_tipo_de_logradouro, self.logradouro) if p)
        activity = None
        if self.cnae_fiscal is not None:
            activity = Activity(code=str(self.cnae_fiscal), description=self.cnae_fiscal_descricao)
        headquarters = None
        if self.identificador_matriz_filial in (1, 2):
            headquarters = self.identificador_matriz_filial == 1
        return Company(
            cnpj=self.cnpj,
            legal_name=_TRAILING_CPF.sub("", self.razao_social) or self.razao_social,
            trade_name=self.nome_fantasia,
            status=self.descricao_situacao_cadastral,
            opened_on=self.data_inicio_atividade,
            legal_nature=self.natureza_juridica,
            size=self.porte,
            main_activity=activity,
            headquarters=headquarters,
            address=CompanyAddress(
                street=street or None,
                number=self.numero,
                complement=self.complemento,
                district=self.bairro,
                city=self.municipio,
                state=self.uf,
                cep=self.cep,
            ),
        )


class _Coordinates(_Upstream):
    latitude: Annotated[float | None, BeforeValidator(_blank_to_none)] = None
    longitude: Annotated[float | None, BeforeValidator(_blank_to_none)] = None


class _Location(_Upstream):
    coordinates: _Coordinates = _Coordinates()


class _Ibge(_Upstream):
    city: Text = None


class _UpstreamAddress(_Upstream):
    cep: str
    state: str
    city: str
    neighborhood: Text = None
    street: Text = None
    ibge: _Ibge | None = None
    location: _Location | None = None

    def to_address(self) -> Address:
        coordinates = self.location.coordinates if self.location else _Coordinates()
        return Address(
            cep=self.cep,
            state=self.state,
            city=self.city,
            district=self.neighborhood,
            street=self.street,
            ibge_city_code=self.ibge.city if self.ibge else None,
            latitude=coordinates.latitude,
            longitude=coordinates.longitude,
        )


class BrasilApiClient:
    """Implements ``ports.LookupClient`` on top of an ``httpx.AsyncClient``."""

    def __init__(
        self, http: httpx.AsyncClient, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._http = http
        self._clock = clock
        # While BrasilAPI's Retry-After runs, answer 503 locally instead of calling
        # again: retrying during the window only extends the block for everybody.
        self._blocked_until = 0.0

    async def company(self, cnpj: Cnpj) -> Company:
        payload = await self._get_json(f"cnpj/v1/{cnpj}")
        return _parse(_UpstreamCompany, payload).to_company()

    async def address(self, cep: Cep) -> Address:
        payload = await self._get_json(f"cep/v2/{cep}")
        return _parse(_UpstreamAddress, payload).to_address()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get_json(self, path: str) -> Any:
        wait = self._blocked_until - self._clock()
        if wait > 0:
            raise UpstreamRateLimitedError(math.ceil(wait))
        try:
            # identity: a compressed body would be inflated before the size check.
            async with self._http.stream(
                "GET", path, follow_redirects=False, headers={"Accept-Encoding": "identity"}
            ) as response:
                try:
                    _raise_for_status(response)
                except UpstreamRateLimitedError as exc:
                    self._blocked_until = self._clock() + exc.retry_after
                    raise
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise UpstreamBadPayloadError
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BODY_BYTES:
                        raise UpstreamBadPayloadError
        except httpx.TimeoutException:
            raise UpstreamTimeoutError from None
        except httpx.HTTPError:
            raise UpstreamUnavailableError from None
        try:
            return json.loads(body)
        except ValueError:
            raise UpstreamBadPayloadError from None


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == httpx.codes.OK:
        return
    if status == httpx.codes.NOT_FOUND:
        raise NotFoundError
    if status == httpx.codes.BAD_REQUEST:
        raise UpstreamRejectedError
    if status == httpx.codes.TOO_MANY_REQUESTS:
        raise UpstreamRateLimitedError(_retry_after(response.headers.get("Retry-After")))
    raise UpstreamUnavailableError


def _retry_after(header: str | None) -> int:
    """Seconds to wait, clamped; the HTTP-date form falls back to the default."""
    if header is None or not (header.isascii() and header.isdigit()):
        return DEFAULT_RETRY_AFTER
    return max(1, min(int(header), MAX_RETRY_AFTER))


def _parse[M: _Upstream](model: type[M], payload: Any) -> M:
    try:
        return model.model_validate(payload)
    except ValidationError:
        raise UpstreamBadPayloadError from None
