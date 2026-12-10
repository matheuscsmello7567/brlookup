"""The two seams of the app. The service depends on these, never on httpx or Redis."""

from __future__ import annotations

from typing import Protocol

from .identifiers import Cep, Cnpj
from .models import Address, Company


class LookupClient(Protocol):
    """Where company and address data come from (BrasilAPI in production)."""

    async def company(self, cnpj: Cnpj) -> Company: ...

    async def address(self, cep: Cep) -> Address: ...

    async def aclose(self) -> None: ...


class Cache(Protocol):
    """A byte store with expiry. Implementations must not raise on backend outages."""

    async def get(self, key: str) -> bytes | None: ...

    async def set(self, key: str, value: bytes, ttl: int) -> None: ...

    async def aclose(self) -> None: ...
