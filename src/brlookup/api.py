"""FastAPI app: routes, error mapping, rate limit and wiring (composition root)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, Path, Request, Response
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .brasilapi import BrasilApiClient
from .cache import MemoryCache, RedisCache
from .config import Settings
from .errors import (
    BrLookupError,
    InvalidInputError,
    NotFoundError,
    UpstreamBadPayloadError,
    UpstreamRateLimitedError,
    UpstreamRejectedError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from .identifiers import parse_cep, parse_cnpj
from .models import Address, Company, ErrorBody, Health
from .ports import Cache
from .ratelimit import FixedWindowRateLimiter, client_key
from .service import LookupService

logger = logging.getLogger(__name__)

SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}

_STATUS: dict[type[BrLookupError], int] = {
    InvalidInputError: 422,
    NotFoundError: 404,
    UpstreamRejectedError: 422,
    UpstreamRateLimitedError: 503,
    UpstreamUnavailableError: 502,
    UpstreamBadPayloadError: 502,
    UpstreamTimeoutError: 504,
}


def _error(description: str) -> dict[str, Any]:
    return {"model": ErrorBody, "description": description}


_LOOKUP_ERRORS: dict[int | str, dict[str, Any]] = {
    404: _error("Not found on BrasilAPI (`not_found`)."),
    422: _error("Invalid input (`invalid_cnpj`, `invalid_cep`) or `upstream_rejected`."),
    429: _error("Too many requests from this client (`rate_limited`); see Retry-After."),
    502: _error("BrasilAPI failed (`upstream_unavailable`, `upstream_bad_payload`)."),
    503: _error("BrasilAPI is rate limiting us (`upstream_rate_limited`); see Retry-After."),
    504: _error("BrasilAPI timed out (`upstream_timeout`)."),
}

_DESCRIPTION = """
Looks up Brazilian **CNPJ** (company) and **CEP** (postal code) data on
[BrasilAPI](https://brasilapi.com.br), validates the input first, caches the
answers and turns upstream failures into stable, documented errors.

Every error body has the same shape: `{"code": "...", "message": "..."}`.
The `X-Cache` header says whether the answer came from the cache (`HIT`) or not (`MISS`).
"""


def create_app(
    settings: Settings | None = None,
    *,
    service: LookupService | None = None,
    limiter: FixedWindowRateLimiter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the app. Tests inject service, limiter or transport; production passes none."""
    settings = settings or Settings()
    limiter = limiter or FixedWindowRateLimiter(
        settings.rate_limit_requests, settings.rate_limit_window_seconds
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.service = service or _build_service(settings, transport)
        try:
            yield
        finally:
            await app.state.service.aclose()

    app = FastAPI(
        title="brlookup",
        version=__version__,
        description=_DESCRIPTION,
        lifespan=lifespan,
    )
    _install_middleware(app, limiter)
    _install_error_handlers(app)
    _install_routes(app)
    return app


def _build_service(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> LookupService:
    http = httpx.AsyncClient(
        base_url=settings.base_url + "/",
        timeout=httpx.Timeout(
            settings.read_timeout_seconds, connect=settings.connect_timeout_seconds
        ),
        limits=httpx.Limits(max_connections=20),
        headers={"User-Agent": f"brlookup/{__version__}", "Accept": "application/json"},
        follow_redirects=False,
        transport=transport,
    )
    cache: Cache
    if settings.redis_url:
        cache = RedisCache.from_url(settings.redis_url)
    else:
        cache = MemoryCache(settings.cache_max_entries)
    return LookupService(
        BrasilApiClient(http),
        cache,
        ttl=settings.cache_ttl_seconds,
        not_found_ttl=settings.not_found_ttl_seconds,
    )


def _body(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _install_middleware(app: FastAPI, limiter: FixedWindowRateLimiter) -> None:
    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.url.path.startswith("/v1/"):
            # The socket peer. X-Forwarded-For is honored only when
            # BRLOOKUP_FORWARDED_ALLOW_IPS names the proxy (see README, "Deploying").
            client = request.client.host if request.client else "unknown"
            wait = limiter.hit(client_key(client))
            if wait is not None:
                response: Response = JSONResponse(
                    _body("rate_limited", "Muitas requisições. Tente novamente mais tarde."),
                    status_code=429,
                    headers={"Retry-After": str(wait)},
                )
            else:
                response = await call_next(request)
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(BrLookupError)
    async def domain_error(_: Request, exc: BrLookupError) -> JSONResponse:
        headers = {}
        if isinstance(exc, UpstreamRateLimitedError):
            headers["Retry-After"] = str(exc.retry_after)
        # Walk the MRO: a future subclass inherits its parent's status instead of
        # crashing this handler with a KeyError.
        status = next((_STATUS[t] for t in type(exc).__mro__ if t in _STATUS), 502)
        return JSONResponse(_body(exc.code, exc.message), status_code=status, headers=headers)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            _body(f"http_{exc.status_code}", str(exc.detail)),
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        # Full traceback goes to the server log only; the client gets a fixed text.
        logger.error("unhandled error", exc_info=exc)
        # This handler runs outside the middleware stack, so set the headers here too.
        return JSONResponse(
            _body("internal_error", "Erro interno."), status_code=500, headers=SECURITY_HEADERS
        )


def _get_service(request: Request) -> LookupService:
    service: LookupService = request.app.state.service
    return service


ServiceDep = Annotated[LookupService, Depends(_get_service)]


def _install_routes(app: FastAPI) -> None:
    @app.get("/health", response_model=Health, tags=["ops"], summary="Liveness check")
    async def health() -> Health:
        """Answers without calling BrasilAPI: an upstream outage must not restart us."""
        return Health(status="ok")

    @app.get(
        # :path lets a masked CNPJ (12.ABC.345/01DE-35) in, slash included.
        "/v1/cnpj/{cnpj:path}",
        response_model=Company,
        responses=_LOOKUP_ERRORS,
        tags=["lookup"],
        summary="Look up a company by CNPJ",
    )
    async def get_company(
        cnpj: Annotated[
            str,
            Path(
                description="Numeric or alphanumeric CNPJ, with or without mask.",
                examples=["11222333000181", "12.ABC.345/01DE-35"],
            ),
        ],
        service: ServiceDep,
        response: Response,
    ) -> Company:
        result = await service.company(parse_cnpj(cnpj))
        response.headers["X-Cache"] = "HIT" if result.cached else "MISS"
        return result.value

    @app.get(
        "/v1/cep/{cep}",
        response_model=Address,
        responses=_LOOKUP_ERRORS,
        tags=["lookup"],
        summary="Look up an address by CEP",
    )
    async def get_address(
        cep: Annotated[
            str, Path(description="8 digits, with or without dash.", examples=["01001-000"])
        ],
        service: ServiceDep,
        response: Response,
    ) -> Address:
        result = await service.address(parse_cep(cep))
        response.headers["X-Cache"] = "HIT" if result.cached else "MISS"
        return result.value
