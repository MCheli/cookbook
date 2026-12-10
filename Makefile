# One-command setup and checks. Needs uv (https://docs.astral.sh/uv/) and pnpm 10
# (`corepack enable` with Node 24 from .nvmrc picks the version in package.json).
# The backend tests and `make dev` need Postgres on :5433 (see README).

.PHONY: setup test lint dev dev-backend dev-frontend e2e

setup: ## Install the backend venv (backend/.venv, Python from .python-version) and the Node packages
	cd backend && uv sync --frozen
	cd frontend && pnpm install --frozen-lockfile
	cd e2e && pnpm install --frozen-lockfile

test: ## Backend tests (pytest, needs Postgres) and frontend unit tests (vitest)
	cd backend && uv run --frozen pytest -q
	cd frontend && pnpm test

lint: ## ruff + black on the backend, eslint on the frontend
	cd backend && uv run --frozen ruff check . && uv run --frozen black --check .
	cd frontend && pnpm lint

dev: ## Backend on :8001 and Vite on :5173 (proxies /api to :8001); Ctrl-C stops both
	$(MAKE) -j2 dev-backend dev-frontend

dev-backend:
	cd backend && uv run --frozen alembic upgrade head && uv run --frozen uvicorn app.main:app --reload --port 8001

dev-frontend:
	cd frontend && pnpm dev

e2e: ## Playwright browser checks against a running app (see e2e/README.md)
	cd e2e && pnpm exec playwright install webkit chromium && pnpm exec playwright test
