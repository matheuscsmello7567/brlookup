"""Per-client fixed-window rate limit, kept in memory and bounded in size."""

from __future__ import annotations

import ipaddress
import math
import time
from collections import OrderedDict
from collections.abc import Callable


class FixedWindowRateLimiter:
    """``limit`` requests per ``window_seconds`` for each client key (the IP).

    Fixed windows allow a burst of up to 2x ``limit`` across a window edge;
    that is accepted here in exchange for O(1) memory per client.
    """

    def __init__(
        self,
        limit: int,
        window_seconds: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_clients: int = 10_000,
    ) -> None:
        if limit < 1 or window_seconds < 1 or max_clients < 1:
            raise ValueError("limit, window_seconds and max_clients must be positive")
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._max_clients = max_clients
        # key -> (window start, requests in this window). Ordered by window start,
        # oldest first: a key moves to the end only when its window restarts, so
        # expired entries are always at the front.
        self._clients: OrderedDict[str, tuple[float, int]] = OrderedDict()

    @property
    def tracked_clients(self) -> int:
        return len(self._clients)

    def hit(self, key: str) -> int | None:
        """Count one request. Return ``None`` if allowed, else seconds to wait."""
        now = self._clock()
        entry = self._clients.get(key)
        if entry is None or now - entry[0] >= self._window:
            if entry is None:
                self._make_room(now)
            self._clients[key] = (now, 0)
            self._clients.move_to_end(key)
        start, count = self._clients[key]
        if count >= self._limit:
            return max(1, math.ceil(start + self._window - now))
        self._clients[key] = (start, count + 1)
        return None

    def _make_room(self, now: float) -> None:
        """Free one slot for a new client: drop expired windows, else the oldest one.

        Expired windows sit at the front, so the scan stops at the first live one
        instead of walking every tracked client on each new request.
        """
        while self._clients:
            start, _ = next(iter(self._clients.values()))
            if now - start < self._window:
                break
            self._clients.popitem(last=False)
        while len(self._clients) >= self._max_clients:
            self._clients.popitem(last=False)


def client_key(host: str) -> str:
    """The rate-limit bucket for a client address.

    IPv6 is grouped by /56: a home connection usually gets a /56 and a VPS a /48,
    so per-address (or per-/64) buckets would let one customer rotate through
    thousands of quotas. A whole /48 maps to at most 256 buckets.
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.IPv6Network((address, 56), strict=False))
    return str(address)
