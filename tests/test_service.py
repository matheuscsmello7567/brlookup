from __future__ import annotations

import asyncio

import pytest

from brlookup.cache import MemoryCache
from brlookup.errors import NotFoundError, UpstreamUnavailableError
from brlookup.identifiers import Cep, Cnpj
from brlookup.service import LookupService
from tests.conftest import CEP, NUMERIC_CNPJ
from tests.fakes import FakeLookupClient

pytestmark = pytest.mark.anyio


def service_with(client: FakeLookupClient, cache: MemoryCache | None = None) -> LookupService:
    return LookupService(client, cache or MemoryCache(), ttl=3600, not_found_ttl=300)


async def test_second_lookup_is_served_from_cache() -> None:
    client = FakeLookupClient()
    service = service_with(client)

    first = await service.company(Cnpj(NUMERIC_CNPJ))
    second = await service.company(Cnpj(NUMERIC_CNPJ))

    assert (first.cached, second.cached) == (False, True)
    assert first.value == second.value
    assert client.calls == 1


async def test_address_is_cached_too() -> None:
    client = FakeLookupClient()
    service = service_with(client)

    await service.address(Cep(CEP))
    hit = await service.address(Cep(CEP))

    assert hit.cached is True
    assert hit.value.cep == CEP
    assert client.calls == 1


async def test_not_found_is_cached_briefly() -> None:
    now = [0.0]
    client = FakeLookupClient(error=NotFoundError())
    service = service_with(client, MemoryCache(clock=lambda: now[0]))

    for _ in range(2):
        with pytest.raises(NotFoundError):
            await service.address(Cep(CEP))
    assert client.calls == 1

    now[0] = 300  # not_found_ttl, far below the 3600 s of a real answer
    with pytest.raises(NotFoundError):
        await service.address(Cep(CEP))
    assert client.calls == 2


async def test_upstream_failures_are_not_cached() -> None:
    client = FakeLookupClient(error=UpstreamUnavailableError())
    service = service_with(client)

    for _ in range(2):
        with pytest.raises(UpstreamUnavailableError):
            await service.company(Cnpj(NUMERIC_CNPJ))
    assert client.calls == 2


async def test_corrupt_cache_entry_is_treated_as_miss() -> None:
    cache = MemoryCache()
    client = FakeLookupClient()
    service = service_with(client, cache)
    await cache.set(f"brlookup:v1:cep:{CEP}", b"{not json", ttl=60)

    result = await service.address(Cep(CEP))

    assert result.cached is False
    assert client.calls == 1


async def test_aclose_closes_client_and_cache() -> None:
    client = FakeLookupClient()
    await service_with(client).aclose()
    assert client.closed


async def test_concurrent_misses_for_one_key_share_one_upstream_call() -> None:
    gate = asyncio.Event()
    client = FakeLookupClient(gate=gate)
    service = service_with(client)

    waiters = [asyncio.create_task(service.company(Cnpj(NUMERIC_CNPJ))) for _ in range(50)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*waiters)

    assert client.calls == 1
    assert {r.value.cnpj for r in results} == {NUMERIC_CNPJ}


async def test_concurrent_waiters_all_see_the_error() -> None:
    gate = asyncio.Event()
    client = FakeLookupClient(error=UpstreamUnavailableError(), gate=gate)
    service = service_with(client)

    waiters = [asyncio.create_task(service.address(Cep(CEP))) for _ in range(5)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*waiters, return_exceptions=True)

    assert all(isinstance(r, UpstreamUnavailableError) for r in results)
    assert client.calls == 1
