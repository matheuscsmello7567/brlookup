"""Settings, read from ``BRLOOKUP_*`` environment variables (see .env.example)."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BRLOOKUP_", frozen=True)

    base_url: str = "https://brasilapi.com.br/api"
    connect_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    read_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    cache_ttl_seconds: int = Field(default=86_400, gt=0)
    not_found_ttl_seconds: int = Field(default=300, gt=0)
    cache_max_entries: int = Field(default=10_000, gt=0)
    redis_url: str | None = None
    rate_limit_requests: int = Field(default=60, gt=0)
    rate_limit_window_seconds: int = Field(default=60, gt=0)
    #: Proxy addresses whose X-Forwarded-For is trusted (uvicorn syntax). Unset: none.
    forwarded_allow_ips: str | None = None
    host: str = "127.0.0.1"
    port: int = Field(default=8000, gt=0, lt=65_536)

    @field_validator("redis_url", "forwarded_allow_ips", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        """``NAME=`` copied from .env.example means "not set", not "empty string"."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("base_url")
    @classmethod
    def _plain_https(cls, value: str) -> str:
        """Only operators set this, but a typo must not send traffic in clear text."""
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("base_url must be a plain https:// URL without credentials")
        return value.rstrip("/")
