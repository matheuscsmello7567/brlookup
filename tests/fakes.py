"""Test doubles that satisfy the ports in brlookup.ports."""

from __future__ import annotations

import asyncio

from brlookup.identifiers import Cep, Cnpj
from brlookup.models import Address, Company, CompanyAddress


def make_company(cnpj: str) -> Company:
    return Company(
        cnpj=cnpj,
        legal_name="EMPRESA EXEMPLO LTDA",
        trade_name=None,
        status="ATIVA",
        opened_on=None,
        legal_nature=None,
        size=None,
        main_activity=None,
        headquarters=True,
        address=CompanyAddress(),
    )


def make_address(cep: str) -> Address:
    return Address(cep=cep, state="SP", city="São Paulo")


class FakeLookupClient:
    """Answers from memory, counts calls, and can be told to fail."""

    def __init__(self, error: Exception | None = None, gate: asyncio.Event | None = None) -> None:
        self.error = error
        self.gate = gate
        self.calls = 0
        self.closed = False

    async def company(self, cnpj: Cnpj) -> Company:
        await self._answer()
        return make_company(cnpj)

    async def address(self, cep: Cep) -> Address:
        await self._answer()
        return make_address(cep)

    async def _answer(self) -> None:
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error

    async def aclose(self) -> None:
        self.closed = True
