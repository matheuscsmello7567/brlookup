"""Cache implementations of ``ports.Cache``: in-memory (default) and Redis (optional)."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - redis is an optional extra
    import redis.asyncio

logger = logging.getLogger(__name__)


class MemoryCache:
    """LRU dict with per-entry expiry. Bounded, so a key flood cannot eat the RAM.

    Not shared between processes: run one worker, or use ``RedisCache``.
    """

    def __init__(
        self, max_entries: int = 10_000, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[str, tuple[float, bytes]] = OrderedDict()

    async def get(self, key: str) -> bytes | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        self._entries[key] = (self._clock() + ttl, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    async def aclose(self) -> None:
        self._entries.clear()


class RedisCache:
    """Shared cache for several workers or replicas.

    A Redis outage degrades to "cache miss" instead of failing the request:
    the cache is an optimization, BrasilAPI is the source of truth.
    """

    def __init__(self, client: redis.asyncio.Redis) -> None:
        self.client = client

    @classmethod
    def from_url(cls, url: str) -> RedisCache:
        import redis.asyncio  # noqa: PLC0415 - imported only when Redis is configured

        return cls(redis.asyncio.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1))

    async def get(self, key: str) -> bytes | None:
        import redis.exceptions  # noqa: PLC0415

        try:
            value = await self.client.get(key)
        except redis.exceptions.RedisError as exc:
            logger.warning("redis get failed: %s", type(exc).__name__)
            return None
        return value if isinstance(value, bytes) else None

    async def set(self, key: str, value: bytes, ttl: int) -> None:
        import redis.exceptions  # noqa: PLC0415

        try:
            await self.client.set(key, value, ex=ttl)
        except redis.exceptions.RedisError as exc:
            logger.warning("redis set failed: %s", type(exc).__name__)

    async def aclose(self) -> None:
        await self.client.aclose()
