# syntax=docker/dockerfile:1.7

# ---- Stage 1: Build the Vue frontend ----
FROM node:24.23.0-alpine AS frontend-build
# pnpm (the version in package.json's packageManager) lives in this build stage only.
RUN corepack enable && corepack prepare pnpm@10.34.9 --activate
WORKDIR /app/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

# ---- Stage 2: Python deps (build toolchain lives here only) ----
FROM python:3.11.18-slim AS python-deps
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
FROM python:3.11.18-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PATH=/opt/venv/bin:$PATH
# Pango/HarfBuzz are what WeasyPrint draws PDFs with; the fonts cover text and the recipe emoji.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
      libpq5 ca-certificates libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
      fonts-dejavu-core fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir pip==26.3 setuptools==84.2.1 wheel==0.48.0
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
