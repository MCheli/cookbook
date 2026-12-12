# syntax=docker/dockerfile:1.7

# ---- Stage 1: Build the Vue frontend ----
# When the tag moves, set .nvmrc to match.
FROM node:24.24.0-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4 AS frontend-build
# pnpm (the version in package.json's packageManager) lives in this build stage only.
RUN corepack enable && corepack prepare pnpm@10.34.9 --activate
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

# ---- Stage 2: Python deps (build toolchain lives here only) ----
FROM python:3.11.18-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS python-deps
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*
# uv.lock pins every library, so a rebuild never pulls new versions. uv is bind-mounted for this
# one step and never lands in an image; test and lint tools (the dev group) stay out.
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3.11
WORKDIR /tmp/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ---- Stage 3: Runtime (no compiler, no curl) ----
# Same tag and digest as python-deps; bump them together.
FROM python:3.11.18-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH
# Pango/HarfBuzz are what WeasyPrint draws PDFs with; the fonts cover text and the recipe emoji.
# `upgrade` takes Debian fixes newer than the base (libc6 and friends). The app runs from
# /opt/venv, so the system pip, setuptools and wheel are removed rather than upgraded: nothing
# uses them at runtime, and pip vendors setuptools 70.3.0, which scanners flag and no pip
# release has replaced yet.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
      libpq5 ca-certificates libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
      fonts-dejavu-core fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip setuptools wheel
COPY --from=python-deps /opt/venv /opt/venv
RUN useradd --uid 1000 --create-home --shell /bin/bash app
WORKDIR /app
COPY backend/ ./backend/
COPY --from=frontend-build /app/frontend/dist ./static/
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && rm -f /app/backend/.env && chown -R app:app /app
USER app
WORKDIR /app/backend
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=30s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).read()"]
ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers", "--forwarded-allow-ips", "*"]
