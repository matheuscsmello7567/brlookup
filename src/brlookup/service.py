"""Use cases: look up a company or an address, cache-aside."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from .errors import NotFoundError
from .identifiers import Cep, Cnpj
from .models import Address, Company
from .ports import Cache, LookupClient

#: Bump when a response model changes shape, so old entries are ignored.
KEY_PREFIX = "brlookup:v1:"
#: Stored for "not found" answers. Never valid JSON, so it cannot clash with a value.
_NOT_FOUND = b"\x00not-found"


@dataclass(frozen=True, slots=True)
class Lookup[T]:
    value: T
    cached: bool


class LookupService:
    def __init__(
        self, client: LookupClient, cache: Cache, *, ttl: int, not_found_ttl: int
    ) -> None:
        self._client = client
        self._cache = cache
        self._ttl = ttl
        self._not_found_ttl = not_found_ttl
        # One upstream call per key at a time: concurrent misses wait for it.
        self._in_flight: dict[str, asyncio.Task[Any]] = {}

    async def company(self, cnpj: Cnpj) -> Lookup[Company]:
        return await self._cached(f"cnpj:{cnpj}", Company, lambda: self._client.company(cnpj))

    async def address(self, cep: Cep) -> Lookup[Address]:
        return await self._cached(f"cep:{cep}", Address, lambda: self._client.address(cep))

    async def aclose(self) -> None:
        await self._client.aclose()
        await self._cache.aclose()

    async def _cached[M: BaseModel](
        self, key: str, model: type[M], fetch: Callable[[], Awaitable[M]]
    ) -> Lookup[M]:
        key = KEY_PREFIX + key
        hit = await self._cache.get(key)
        if hit == _NOT_FOUND:
            raise NotFoundError
        if hit is not None:
            try:
                return Lookup(model.model_validate_json(hit), cached=True)
            except ValidationError:
                pass  # corrupt or stale entry: fetch again and overwrite it
        task = self._in_flight.get(key)
        if task is None:
            task = asyncio.create_task(self._fetch_and_store(key, fetch))
            self._in_flight[key] = task
            task.add_done_callback(lambda _: self._in_flight.pop(key, None))
        # shield: a client that disconnects must not cancel the call others wait on.
        value: M = await asyncio.shield(task)
        return Lookup(value, cached=False)

    async def _fetch_and_store[M: BaseModel](
        self, key: str, fetch: Callable[[], Awaitable[M]]
    ) -> M:
        try:
            value = await fetch()
        except NotFoundError:
            # Short negative cache: repeated lookups of a missing CNPJ must not
            # turn into repeated upstream calls (and a 429 for everybody).
            await self._cache.set(key, _NOT_FOUND, self._not_found_ttl)
            raise
        await self._cache.set(key, value.model_dump_json().encode(), self._ttl)
        return value
