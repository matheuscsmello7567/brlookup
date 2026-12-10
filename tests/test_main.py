from __future__ import annotations

from typing import Any

import pytest
import uvicorn

from brlookup import __main__ as entry


def test_main_runs_uvicorn_with_the_app_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setenv("BRLOOKUP_PORT", "9000")

    entry.main()

    ((args, kwargs),) = calls
    assert args == ("brlookup.api:create_app",)
    assert kwargs["factory"] is True
    assert kwargs["port"] == 9000
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["server_header"] is False
    # The access log would keep "who looked up which CNPJ" (a MEI CNPJ is a person).
    assert kwargs["access_log"] is False
    assert kwargs["proxy_headers"] is False


def test_trusted_proxy_enables_forwarded_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: calls.append(k))
    monkeypatch.setenv("BRLOOKUP_FORWARDED_ALLOW_IPS", "10.0.0.2")

    entry.main()

    assert calls[0]["proxy_headers"] is True
    assert calls[0]["forwarded_allow_ips"] == "10.0.0.2"
