"""Render docs/demo.gif from real responses of the brlookup app.

Run from the repository root:

    uv run --with "pillow>=11" python docs/make_demo.py

The app runs in-process with its real adapter, cache and error handlers; only the
network is replaced by a stub that serves synthetic data, so the GIF is
reproducible and shows no real company. Pillow is needed here only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brlookup.api import create_app
from brlookup.config import Settings
from tests.conftest import address_payload, company_payload

OUTPUT = Path(__file__).with_name("demo.gif")
WIDTH, MARGIN, LINE, FONT_SIZE, ROWS = 900, 16, 22, 16, 16
INK = {
    "text": (222, 224, 230),
    "cmd": (110, 170, 240),
    "ok": (120, 200, 120),
    "warn": (235, 190, 90),
    "err": (240, 100, 100),
}
STEPS = [
    "/v1/cnpj/11.222.333/0001-81",
    "/v1/cnpj/11222333000181",
    "/v1/cnpj/12.ABC.345/01DE-35",
    "/v1/cep/01001-000",
    "/v1/cep/0100",
    "/v1/cep/99999999",
]


def stub(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/12ABC34501DE35"):
        return httpx.Response(200, json=company_payload("12ABC34501DE35"))
    if "/cnpj/" in path:
        return httpx.Response(200, json=company_payload())
    if path.endswith("/99999999"):
        return httpx.Response(429, headers={"Retry-After": "30"})
    return httpx.Response(200, json=address_payload())


def transcript() -> list[list[tuple[str, str]]]:
    """One screen of colored lines per request."""
    app = create_app(
        Settings(base_url="https://brasilapi.test/api"), transport=httpx.MockTransport(stub)
    )
    screens: list[list[tuple[str, str]]] = []
    with TestClient(app) as client:
        for path in STEPS:
            response = client.get(path)
            status = response.status_code
            color = "ok" if status < 400 else "warn" if status < 500 else "err"
            lines = [("cmd", f"$ curl localhost:8000{path}"), (color, f"HTTP {status}")]
            for header in ("X-Cache", "Retry-After"):
                if header in response.headers:
                    lines.append(("text", f"{header}: {response.headers[header]}"))
            body = json.dumps(response.json(), ensure_ascii=False, indent=2).splitlines()
            lines += [("text", row) for row in body[: ROWS - len(lines) - 1]]
            if len(body) > ROWS - len(lines):
                lines.append(("text", "  ..."))
            screens.append(lines)
    return screens


def font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("DejaVuSansMono.ttf", "consola.ttf", "Menlo.ttc"):
        try:
            return ImageFont.truetype(name, FONT_SIZE)
        except OSError:
            continue
    return ImageFont.load_default()


def render(
    lines: list[tuple[str, str]], face: ImageFont.FreeTypeFont | ImageFont.ImageFont
) -> Image.Image:
    image = Image.new("RGB", (WIDTH, MARGIN * 2 + LINE * ROWS), (24, 26, 33))
    draw = ImageDraw.Draw(image)
    for row, (kind, text) in enumerate(lines):
        draw.text((MARGIN, MARGIN + row * LINE), text, font=face, fill=INK[kind])
    return image


def main() -> None:
    face = font()
    frames = [render(screen, face) for screen in transcript()]
    frames[0].save(OUTPUT, save_all=True, append_images=frames[1:], duration=2600, loop=0)
    print(f"wrote {OUTPUT} ({len(frames)} frames)")


if __name__ == "__main__":
    main()
