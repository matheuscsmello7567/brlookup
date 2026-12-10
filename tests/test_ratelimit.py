from __future__ import annotations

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
        ("2001:db8:1:1::1", "2001:db8:1:1::/64"),
        ("2001:db8:1:1:ffff:ffff:ffff:ffff", "2001:db8:1:1::/64"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("testclient", "testclient"),
    ],
)
def test_client_key_groups_an_ipv6_64_as_one_client(host: str, key: str) -> None:
    assert client_key(host) == key


def test_one_ipv6_64_shares_one_quota() -> None:
    limiter = FixedWindowRateLimiter(limit=60, window_seconds=60)
    allowed = sum(limiter.hit(client_key(f"2001:db8:1:1::{i:x}")) is None for i in range(1000))
    assert allowed == 60
