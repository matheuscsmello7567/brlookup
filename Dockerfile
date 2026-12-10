# syntax=docker/dockerfile:1
# Build stage: resolve the locked dependencies into a virtualenv.
FROM python:3.13-slim AS builder
# git: br-docs-validator is pinned to a commit of its GitHub repository.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --extra redis --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --extra redis --no-editable

# Runtime stage: no compiler, no git, no uv, no root.
FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home brlookup
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    BRLOOKUP_HOST=0.0.0.0 \
    BRLOOKUP_PORT=8000
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --start-interval=1s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"BRLOOKUP_PORT\"]}/health', timeout=2)"]
CMD ["brlookup"]
