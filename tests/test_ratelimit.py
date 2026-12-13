from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator

import pytest

from brlookup.ratelimit import FixedWindowRateLimiter, client_key


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_allows_up_to_limit_then_blocks_with_retry_after() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=2, window_seconds=60, clock=clock)

    assert limiter.hit("1.2.3.4") is None
    assert limiter.hit("1.2.3.4") is None
    clock.now = 15
    assert limiter.hit("1.2.3.4") == 45
    assert limiter.hit("5.6.7.8") is None  # other clients are not affected


def test_window_resets() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=10, clock=clock)
    limiter.hit("a")
    clock.now = 10
    assert limiter.hit("a") is None


def test_memory_stays_bounded_under_many_clients() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=10, clock=clock, max_clients=3)

    for ip in ("a", "b", "c"):
        limiter.hit(ip)
    clock.now = 10  # all three windows expired
    limiter.hit("d")
    assert limiter.tracked_clients == 1

    for ip in ("e", "f", "g"):
        limiter.hit(ip)  # windows still open: the oldest client is dropped
    assert limiter.tracked_clients == 3


def test_retry_after_is_at_least_one_second() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=10, clock=clock)
    limiter.hit("a")
    clock.now = 9.9
    assert limiter.hit("a") == 1


@pytest.mark.parametrize(("limit", "window", "clients"), [(0, 10, 1), (1, 0, 1), (1, 10, 0)])
def test_rejects_nonsense_configuration(limit: int, window: int, clients: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        FixedWindowRateLimiter(limit=limit, window_seconds=window, max_clients=clients)


@pytest.mark.parametrize(
    ("host", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:1::1", "2001:db8:1::/56"),
        ("2001:db8:1:ff:ffff:ffff:ffff:ffff", "2001:db8:1::/56"),
        ("2001:db8:1:100::1", "2001:db8:1:100::/56"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("testclient", "testclient"),
    ],
)
def test_client_key_groups_an_ipv6_56_as_one_client(host: str, key: str) -> None:
    assert client_key(host) == key


def test_one_ipv6_56_shares_one_quota() -> None:
    """Rotating through the 256 /64s of a /56 does not buy more quota."""
    limiter = FixedWindowRateLimiter(limit=60, window_seconds=60)
    allowed = sum(limiter.hit(client_key(f"2001:db8:1:{i:x}::1")) is None for i in range(256))
    assert allowed == 60


def test_a_new_client_does_not_scan_every_live_window() -> None:
    """With the table full of live windows, admitting a client is O(1), not O(n)."""

    visited = 0

    class CountingDict(OrderedDict[str, tuple[float, int]]):
        """Counts every entry handed out by iteration, whatever the method."""

        def __iter__(self) -> Iterator[str]:
            nonlocal visited
            for key in super().__iter__():
                visited += 1
                yield key

        def values(self) -> Iterator[tuple[float, int]]:  # type: ignore[override]
            return (self[key] for key in self)

        def items(self) -> Iterator[tuple[str, tuple[float, int]]]:  # type: ignore[override]
            return ((key, self[key]) for key in self)

    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=5, window_seconds=60, clock=clock, max_clients=1000)
    for i in range(1000):
        limiter.hit(f"c{i}")
    limiter._clients = CountingDict(limiter._clients)
    limiter.hit("newcomer")
    assert visited <= 2
    assert limiter.tracked_clients == 1000
    assert "c0" not in limiter._clients  # the oldest window was evicted


def test_expired_windows_are_dropped_from_the_front_only() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=10, clock=clock, max_clients=3)
    limiter.hit("a")
    clock.now = 5
    limiter.hit("b")
    limiter.hit("c")
    clock.now = 12  # only "a" expired
    limiter.hit("d")
    assert list(limiter._clients) == ["b", "c", "d"]


def test_a_restarted_window_moves_to_the_back() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=10, clock=clock, max_clients=2)
    limiter.hit("a")
    clock.now = 5
    limiter.hit("b")
    clock.now = 11  # "a" restarts its window and is now the newest
    limiter.hit("a")
    clock.now = 12
    limiter.hit("c")  # full: "b" (window from t=5) is the oldest and is evicted
    assert list(limiter._clients) == ["a", "c"]


def test_hits_inside_a_window_do_not_reorder() -> None:
    clock = FakeClock()
    limiter = FixedWindowRateLimiter(limit=5, window_seconds=10, clock=clock, max_clients=2)
    limiter.hit("a")
    limiter.hit("b")
    limiter.hit("a")  # still the window opened first
    limiter.hit("c")
    assert list(limiter._clients) == ["b", "c"]
