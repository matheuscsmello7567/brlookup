"""``brlookup`` / ``python -m brlookup``: serve the API with uvicorn."""

from __future__ import annotations

import uvicorn

from .config import Settings


def main() -> None:
    settings = Settings()
    uvicorn.run(
        "brlookup.api:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        server_header=False,
        # Off: the access log would keep "which client looked up which CNPJ".
        access_log=False,
        proxy_headers=settings.forwarded_allow_ips is not None,
        forwarded_allow_ips=settings.forwarded_allow_ips,
    )


if __name__ == "__main__":  # pragma: no cover
    main()
