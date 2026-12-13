# brlookup

[![CI](https://github.com/matheuscsmello7567/brlookup/actions/workflows/ci.yml/badge.svg)](https://github.com/matheuscsmello7567/brlookup/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> **An HTTP API that looks up Brazilian companies (CNPJ) and addresses (CEP) on
> [BrasilAPI](https://brasilapi.com.br). It validates the input before any request
> goes out, caches the answers and turns upstream failures into clear, documented
> errors. Built for backends that need this data without depending on a public
> API's uptime, rate limits and response format.**

![brlookup answering a CNPJ lookup, a cache hit, an alphanumeric CNPJ, a CEP, an invalid CEP and an upstream rate limit](docs/demo.gif)

<sub>The GIF is rendered by [`docs/make_demo.py`](docs/make_demo.py) from real responses of the app, with BrasilAPI replaced by a stub that serves synthetic data.</sub>

## Endpoints

| Method and path | What it returns |
|---|---|
| `GET /v1/cnpj/{cnpj}` | Company: legal name, status, opening date, main activity (CNAE) and address. Numeric or **alphanumeric** CNPJ (the Receita Federal format from July 2026), with or without mask. |
| `GET /v1/cep/{cep}` | Address: state, city, district, street, IBGE city code and coordinates. `01001000` or `01001-000`. |
| `GET /health` | `{"status": "ok"}`. Never calls BrasilAPI, so an upstream outage does not restart the container. |
| `GET /docs` | Interactive OpenAPI documentation (Swagger UI); the schema is at `/openapi.json`. |

The `X-Cache` header says whether the answer came from the cache (`HIT`) or from BrasilAPI (`MISS`).

### Errors

Every error has the same body, `{"code": "...", "message": "..."}`, so a client can branch on `code`:

| Situation | HTTP | `code` |
|---|---|---|
| Invalid CNPJ or CEP (format or check digits) | 422 | `invalid_cnpj`, `invalid_cep` |
| Not found on BrasilAPI | 404 | `not_found` |
| BrasilAPI refused the value | 422 | `upstream_rejected` |
| This client sent too many requests | 429 + `Retry-After` | `rate_limited` |
| BrasilAPI is down, redirected, or answered garbage | 502 | `upstream_unavailable`, `upstream_bad_payload` |
| BrasilAPI is rate limiting this server | 503 + `Retry-After` | `upstream_rate_limited` |
| BrasilAPI took too long | 504 | `upstream_timeout` |
| Anything unexpected | 500 | `internal_error` (fixed message, details only in the server log) |

## Stack

- **Python 3.12+ and FastAPI**: typed request handling and OpenAPI generated from the code.
- **httpx** (async) for BrasilAPI, with timeouts, no redirects and a response size limit.
- **[br-docs-validator](https://github.com/matheuscsmello7567/br-docs-validator)** for the CNPJ rules. It is project 1 of this portfolio, pinned to a commit.
- **Cache:** in memory with TTL by default, or **Redis**, which is optional (the `redis` extra: `uv sync --extra redis`).
- **Tests:** pytest (100% coverage, no network). **Lint:** ruff. **Types:** mypy `--strict`. **CI:** GitHub Actions, including a Docker build that must reach `healthy`.

## Run

```bash
docker compose up
```

Then open <http://localhost:8000/docs>. This starts the API and Redis, with the API listening only on `127.0.0.1`.

Without Docker you need Python 3.12+ and [uv](https://docs.astral.sh/uv/): `uv run brlookup`.
Settings come from `BRLOOKUP_*` environment variables; all of them are listed with their defaults in [`.env.example`](.env.example).

## Test

```bash
uv run pytest
```

The tests never touch the network. BrasilAPI is replaced by `httpx.MockTransport` and Redis by `fakeredis`. Type check with `uv run mypy`, lint with `uv run ruff check .`.

## Technical decisions

- **Ports and adapters.** The service depends on two `Protocol`s: `LookupClient` for "where data comes from" and `Cache`. BrasilAPI, memory and Redis are adapters behind them, and the app factory is the only place that wires them together. Tests swap any piece without monkeypatching.
- **A curated response contract, not the raw upstream JSON.** BrasilAPI's field names and shape can change without breaking our clients. The partner list (QSA), e-mail and phone numbers are **dropped on purpose**: partner names are personal data (LGPD), and this API has no reason to redistribute them. For the same reason, any CPF-shaped number in the legal or trade name is stripped (a MEI's legal name usually carries the owner's CPF, plain or punctuated), a natural person's business (MEI, empresário individual and similar) comes back without street, number and complement, since that address is usually a home, and uvicorn's access log is off, since it would record which client looked up which CNPJ.
- **Validate before the network.** `Cnpj` and `Cep` are distinct types created only by the parsers, so mypy rejects a raw string where a validated one is expected. Invalid input gets a 422 without spending an upstream request. The CNPJ validation reuses the library from project 1 instead of duplicating the Receita Federal rules.
- **SSRF by construction.** The BrasilAPI host comes only from configuration, must be plain `https://`, redirects are never followed, and the path is built only from validated `[0-9A-Z]` characters. Responses are requested uncompressed and capped at 512 KiB, so a hostile upstream cannot send a decompression bomb.
- **Upstream failures are explicit.** Timeout, 404, 429, 5xx, redirects, invalid JSON, an unexpected schema and oversized bodies each map to one documented `code`. BrasilAPI's 429 becomes our **503** with `Retry-After`, because the client did nothing wrong: the shared upstream quota ran out. Our own **429** is reserved for this client's rate limit. During BrasilAPI's `Retry-After` window the app answers 503 locally instead of calling again, because hammering a rate-limited upstream only extends the block for every user.
- **Cache-aside with a short negative cache.** Successful answers stay 24 h by default. "Not found" stays 5 minutes, so repeated lookups of a missing CNPJ do not become repeated upstream calls. Failures are never cached. Concurrent misses for the same key share one upstream call (single-flight). If Redis goes down, the cache degrades to a miss instead of failing the request.
- **Rate limit without a library.** A fixed window per client takes about 50 lines and holds a bounded number of clients in memory. An IPv6 client is counted per /56: a home connection usually gets a /56 and a VPS a /48, so per-address or per-/64 counting would hand one customer thousands of quotas. The address is the socket peer: `X-Forwarded-For` can be forged by anyone, so it is trusted only from the proxies listed in `BRLOOKUP_FORWARDED_ALLOW_IPS`. The limiter and the in-memory cache are per process: for several workers, use Redis and limit at the proxy as well.
- **Rejected:** retries with backoff and a circuit breaker (the cache already absorbs most of the load, and retrying a 429 makes it worse), authentication (out of scope for a public lookup), and a database.

## Deploying

The image runs as a non-root user, works with a read-only filesystem and has a `HEALTHCHECK` on `/health`.
Put it behind a reverse proxy that terminates TLS, and set `BRLOOKUP_FORWARDED_ALLOW_IPS` to the proxy's address. Without it, every request seems to come from the proxy and all clients share one rate-limit quota.

## License

[MIT](LICENSE)
