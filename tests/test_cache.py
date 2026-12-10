from __future__ import annotations

import fakeredis
import pytest
import redis.asyncio
import redis.exceptions

from brlookup.cache import MemoryCache, RedisCache

pytestmark = pytest.mark.anyio


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_memory_cache_returns_value_until_ttl_expires() -> None:
    clock = FakeClock()
    cache = MemoryCache(max_entries=10, clock=clock)

    await cache.set("k", b"v", ttl=60)
    assert await cache.get("k") == b"v"

    clock.now += 60
    assert await cache.get("k") is None
    assert await cache.get("missing") is None


async def test_memory_cache_evicts_least_recently_used_when_full() -> None:
    cache = MemoryCache(max_entries=2, clock=FakeClock())
    await cache.set("a", b"1", ttl=60)
    await cache.set("b", b"2", ttl=60)
    await cache.get("a")  # "a" is now the most recent
    await cache.set("c", b"3", ttl=60)

    assert await cache.get("b") is None
    assert await cache.get("a") == b"1"
    assert await cache.get("c") == b"3"


async def test_memory_cache_overwrite_keeps_size() -> None:
    cache = MemoryCache(max_entries=1, clock=FakeClock())
    await cache.set("a", b"1", ttl=60)
    await cache.set("a", b"2", ttl=60)
    assert await cache.get("a") == b"2"
    await cache.aclose()


def test_memory_cache_rejects_non_positive_size() -> None:
    with pytest.raises(ValueError, match="max_entries"):
        MemoryCache(max_entries=0)


async def test_redis_cache_round_trip_with_ttl() -> None:
    client = fakeredis.FakeAsyncRedis()
    cache = RedisCache(client)

    await cache.set("k", b"v", ttl=60)

    assert await cache.get("k") == b"v"
    assert 0 < await client.ttl("k") <= 60
    assert await cache.get("missing") is None
    await cache.aclose()


class BrokenRedis(fakeredis.FakeAsyncRedis):
    async def get(self, *args: object, **kwargs: object) -> None:
        raise redis.exceptions.ConnectionError("down")

    async def set(self, *args: object, **kwargs: object) -> None:
        raise redis.exceptions.ConnectionError("down")


async def test_redis_outage_degrades_to_cache_miss() -> None:
    cache = RedisCache(BrokenRedis())

    await cache.set("k", b"v", ttl=60)  # must not raise
    assert await cache.get("k") is None


async def test_redis_cache_from_url_builds_a_lazy_client() -> None:
    cache = RedisCache.from_url("redis://localhost:6379/0")
    assert isinstance(cache.client, redis.asyncio.Redis)
    await cache.aclose()
