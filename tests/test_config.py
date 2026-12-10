from __future__ import annotations

import pytest
from pydantic import ValidationError

from brlookup.config import Settings


def test_defaults_point_to_brasilapi_over_https() -> None:
    settings = Settings()
    assert settings.base_url == "https://brasilapi.com.br/api"
    assert settings.redis_url is None
    assert settings.host == "127.0.0.1"


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRLOOKUP_CACHE_TTL_SECONDS", "10")
    monkeypatch.setenv("BRLOOKUP_RATE_LIMIT_REQUESTS", "5")
    settings = Settings()
    assert settings.cache_ttl_seconds == 10
    assert settings.rate_limit_requests == 5


@pytest.mark.parametrize(
    "url",
    [
        "http://brasilapi.com.br/api",
        "ftp://brasilapi.com.br",
        "https://user:pass@brasilapi.com.br/api",
        "https://brasilapi.com.br/api?x=1",
        "https://brasilapi.com.br/api#frag",
        "not a url",
    ],
)
def test_base_url_must_be_plain_https(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(base_url=url)


def test_empty_optional_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRLOOKUP_REDIS_URL", "")
    monkeypatch.setenv("BRLOOKUP_FORWARDED_ALLOW_IPS", " ")
    settings = Settings()
    assert settings.redis_url is None
    assert settings.forwarded_allow_ips is None


def test_trailing_slash_is_dropped() -> None:
    assert Settings(base_url="https://example.test/api/").base_url == "https://example.test/api"


@pytest.mark.parametrize(
    "field", ["connect_timeout_seconds", "read_timeout_seconds", "cache_ttl_seconds"]
)
def test_numbers_must_be_positive(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: 0})  # type: ignore[arg-type]
