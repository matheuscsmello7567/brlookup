"""HTTP contract: routes, error bodies, headers, rate limit and OpenAPI."""

from __future__ import annotations

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient

from brlookup.api import _build_service, create_app
from brlookup.cache import MemoryCache, RedisCache
from brlookup.config import Settings
from brlookup.errors import (
    BrLookupError,
    NotFoundError,
    UpstreamBadPayloadError,
    UpstreamRateLimitedError,
    UpstreamRejectedError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from brlookup.ratelimit import FixedWindowRateLimiter
from brlookup.service import LookupService
from tests.conftest import ALPHANUMERIC_CNPJ, CEP, NUMERIC_CNPJ, address_payload, company_payload
from tests.fakes import FakeLookupClient


def client_for(
    lookup: FakeLookupClient | None = None,
    limiter: FixedWindowRateLimiter | None = None,
) -> TestClient:
    service = LookupService(lookup or FakeLookupClient(), MemoryCache(), ttl=60, not_found_ttl=60)
    app = create_app(Settings(), service=service, limiter=limiter)
    return TestClient(app, raise_server_exceptions=False)


def test_health() -> None:
    with client_for() as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("raw", [NUMERIC_CNPJ, "11.222.333/0001-81", ALPHANUMERIC_CNPJ.lower()])
def test_cnpj_lookup_accepts_masked_and_alphanumeric(raw: str) -> None:
    with client_for() as client:
        response = client.get(f"/v1/cnpj/{raw}")
    assert response.status_code == 200
    assert response.json()["legal_name"] == "EMPRESA EXEMPLO LTDA"
    assert response.headers["X-Cache"] == "MISS"


def test_second_request_is_a_cache_hit() -> None:
    with client_for() as client:
        client.get(f"/v1/cep/{CEP}")
        cep = client.get("/v1/cep/01001-000")
        client.get(f"/v1/cnpj/{NUMERIC_CNPJ}")
        cnpj = client.get("/v1/cnpj/11.222.333/0001-81")
    assert cep.json()["cep"] == CEP
    assert cep.headers["X-Cache"] == "HIT"
    assert cnpj.json()["cnpj"] == NUMERIC_CNPJ
    assert cnpj.headers["X-Cache"] == "HIT"


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/v1/cnpj/11222333000182", "invalid_cnpj"),
        ("/v1/cnpj/abc", "invalid_cnpj"),
        ("/v1/cnpj/" + "1" * 300, "invalid_cnpj"),
        ("/v1/cep/123", "invalid_cep"),
    ],
)
def test_invalid_input_is_422_without_calling_upstream(path: str, code: str) -> None:
    lookup = FakeLookupClient()
    with client_for(lookup) as client:
        response = client.get(path)
    assert response.status_code == 422
    assert response.json()["code"] == code
    assert lookup.calls == 0


def test_path_tricks_never_reach_upstream() -> None:
    lookup = FakeLookupClient()
    with client_for(lookup) as client:
        traversal = client.get("/v1/cep/..%2F..%2Fadmin")
        cnpj_traversal = client.get("/v1/cnpj/..%2F..%2Fcep%2Fv2%2F01001000")
    assert traversal.status_code == 404  # %2F is decoded first: no route matches
    assert cnpj_traversal.status_code == 422
    assert cnpj_traversal.json()["code"] == "invalid_cnpj"
    assert lookup.calls == 0


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (NotFoundError(), 404, "not_found"),
        (UpstreamRejectedError(), 422, "upstream_rejected"),
        (UpstreamUnavailableError(), 502, "upstream_unavailable"),
        (UpstreamBadPayloadError(), 502, "upstream_bad_payload"),
        (UpstreamTimeoutError(), 504, "upstream_timeout"),
    ],
)
def test_upstream_errors_map_to_stable_responses(error: Exception, status: int, code: str) -> None:
    with client_for(FakeLookupClient(error=error)) as client:
        response = client.get(f"/v1/cep/{CEP}")
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "message"}
    assert body["code"] == code


class _NewTimeoutError(UpstreamTimeoutError):
    code = "upstream_slow_dns"


class _UnmappedError(BrLookupError):
    code = "something_new"


@pytest.mark.parametrize(("error", "status"), [(_NewTimeoutError(), 504), (_UnmappedError(), 502)])
def test_new_error_subclasses_still_get_the_standard_body(error: Exception, status: int) -> None:
    with client_for(FakeLookupClient(error=error)) as client:
        response = client.get(f"/v1/cep/{CEP}")
    assert response.status_code == status
    assert response.json()["code"] == error.code  # type: ignore[attr-defined]


def test_settings_reach_the_http_client_and_the_cache() -> None:
    settings = Settings(connect_timeout_seconds=1.5, read_timeout_seconds=4, cache_max_entries=7)
    service = _build_service(settings, transport=None)
    http = service._client._http  # type: ignore[attr-defined]
    assert http.timeout == httpx.Timeout(4, connect=1.5)
    assert http.follow_redirects is False
    assert str(http.base_url) == "https://brasilapi.com.br/api/"
    assert service._cache._max_entries == 7  # type: ignore[attr-defined]
    assert service._ttl == settings.cache_ttl_seconds
    assert service._not_found_ttl == settings.not_found_ttl_seconds


def test_upstream_rate_limit_becomes_503_with_retry_after() -> None:
    with client_for(FakeLookupClient(error=UpstreamRateLimitedError(retry_after=30))) as client:
        response = client.get(f"/v1/cnpj/{NUMERIC_CNPJ}")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "30"
    assert response.json()["code"] == "upstream_rate_limited"


def test_unexpected_error_does_not_leak_internals() -> None:
    secret = RuntimeError("password=hunter2 at /srv/app/secret.py line 42")
    with client_for(FakeLookupClient(error=secret)) as client:
        response = client.get(f"/v1/cep/{CEP}")
    assert response.status_code == 500
    assert response.json() == {"code": "internal_error", "message": "Erro interno."}
    assert "hunter2" not in response.text
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_unknown_route_uses_the_same_error_shape() -> None:
    with client_for() as client:
        missing = client.get("/nope")
        wrong_method = client.post("/health")
    assert missing.status_code == 404
    assert missing.json()["code"] == "http_404"
    assert wrong_method.status_code == 405
    assert wrong_method.json()["code"] == "http_405"


def test_rate_limit_applies_to_lookups_but_not_to_health() -> None:
    limiter = FixedWindowRateLimiter(limit=1, window_seconds=60, clock=lambda: 0.0)
    with client_for(limiter=limiter) as client:
        assert client.get(f"/v1/cep/{CEP}").status_code == 200
        blocked = client.get(f"/v1/cep/{CEP}")
        health = client.get("/health")
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"
    assert blocked.headers["Retry-After"] == "60"
    assert health.status_code == 200


def test_security_headers() -> None:
    with client_for() as client:
        response = client.get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_openapi_documents_routes_and_errors() -> None:
    with client_for() as client:
        schema = client.get("/openapi.json").json()
    assert schema["info"]["title"] == "brlookup"
    cnpj = schema["paths"]["/v1/cnpj/{cnpj}"]["get"]
    assert {"200", "404", "422", "429", "502", "503", "504"} <= set(cnpj["responses"])
    assert "/v1/cep/{cep}" in schema["paths"]
    assert "/health" in schema["paths"]


def test_default_wiring_talks_to_brasilapi_through_the_configured_transport() -> None:
    """End to end with the real adapter and cache; the network is a MockTransport."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "/cnpj/" in request.url.path:
            return httpx.Response(200, json=company_payload())
        return httpx.Response(200, json=address_payload())

    settings = Settings(base_url="https://brasilapi.test/api")
    app = create_app(settings, transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        assert client.get(f"/v1/cnpj/{NUMERIC_CNPJ}").status_code == 200
        assert client.get(f"/v1/cep/{CEP}").status_code == 200
        assert client.get(f"/v1/cep/{CEP}").headers["X-Cache"] == "HIT"
    assert seen == [
        f"https://brasilapi.test/api/cnpj/v1/{NUMERIC_CNPJ}",
        f"https://brasilapi.test/api/cep/v2/{CEP}",
    ]


def test_redis_is_used_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []

    def fake_from_url(url: str) -> RedisCache:
        built.append(url)
        return RedisCache(fakeredis.FakeAsyncRedis())

    monkeypatch.setattr(RedisCache, "from_url", staticmethod(fake_from_url))
    settings = Settings(redis_url="redis://cache:6379/0")
    app = create_app(
        settings,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=address_payload())),
    )
    with TestClient(app) as client:
        client.get(f"/v1/cep/{CEP}")
        assert client.get(f"/v1/cep/{CEP}").headers["X-Cache"] == "HIT"
    assert built == ["redis://cache:6379/0"]
