.DEFAULT_GOAL := help
PY := .venv/bin/python
PIP := .venv/bin/pip
COMPOSE := docker compose --env-file .env -f deployment/compose.yaml

.PHONY: help setup install env db-up db-down db-status db-reset db-psql \
	redis-build redis-up redis-down redis-status services-up services-down demo-data \
	web streamlit \
	migrate migration-check revision dev ui test test-cov lint format typecheck check \
	compose-config compose-up compose-down clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.venv:
	@if command -v python3.12 >/dev/null 2>&1; then python3.12 -m venv .venv; \
	elif [ -x /opt/homebrew/bin/python3.12 ]; then /opt/homebrew/bin/python3.12 -m venv .venv; \
	else echo "Python 3.12 is required" >&2; exit 1; fi

setup: .venv env ## One-time setup: virtualenv, Python deps, .env
	$(PIP) install --upgrade pip
	$(PIP) install -e ".[dev,localdb]"
	@echo ""
	@echo "Setup complete. Next steps:"
	@echo "  make db-up                 # start PostgreSQL (auto-creates databases)"
	@echo "  make migrate               # apply migrations"
	@echo "  make redis-build           # optional one-time build of redis-server"
	@echo "  make dev                   # API on http://127.0.0.1:8000/docs"

install: ## Reinstall Python dependencies (after editing pyproject.toml)
	$(PIP) install -e ".[dev,localdb]"

env: ## Create .env from .env.example with a random JWT secret (if missing)
	@if [ ! -f .env ]; then \
		SECRET=$$($(PY) -c "import secrets; print(secrets.token_urlsafe(48))"); \
		sed "s|replace-with-a-long-random-string-at-least-32-characters|$$SECRET|" .env.example > .env; \
		echo "Wrote .env with a generated MINDWEAVE_JWT_SECRET"; \
	else echo ".env already exists (left unchanged)"; fi

db-up: ## Start local PostgreSQL (bundled binaries) and ensure roles/databases
	./scripts/db.sh start

db-down: ## Stop local PostgreSQL
	./scripts/db.sh stop

db-status: ## Show local PostgreSQL status
	./scripts/db.sh status

db-reset: ## Delete local PostgreSQL data and recreate a clean cluster
	./scripts/db.sh reset

db-psql: ## Open psql as the mindweave role
	./scripts/db.sh psql

redis-build: ## Build redis-server/redis-cli from source into .tools/redis (one-time)
	./scripts/build-redis.sh

redis-up: ## Start local Redis on 127.0.0.1:6379
	./scripts/redis.sh start

redis-down: ## Stop local Redis
	./scripts/redis.sh stop

redis-status: ## Show local Redis status
	./scripts/redis.sh status

demo-data: ## Generate fictional CSV, XLSX and PDF sources for the demo
	$(PY) scripts/generate_synthetic_demo.py

web: ## Run the Next.js product UI on http://127.0.0.1:5173
	cd frontend-next && if [ ! -d node_modules ]; then npm install; fi && npm run dev

services-up: db-up redis-up ## Start PostgreSQL and Redis

services-down: db-down redis-down ## Stop PostgreSQL and Redis

migrate: ## Apply Alembic migrations to the dev database
	.venv/bin/alembic upgrade head

migration-check: ## Verify ORM models and migrations agree
	.venv/bin/alembic check

revision: ## Autogenerate a migration: make revision m="message"
	@test -n "$(m)" || (echo 'Usage: make revision m="message"' >&2 && exit 1)
	.venv/bin/alembic revision --autogenerate -m "$(m)"

dev: ## Run the API with auto-reload on http://127.0.0.1:8000
	.venv/bin/uvicorn mindweave.backend.main:app --reload --reload-dir mindweave --host 127.0.0.1 --port 8000

ui: web ## Run the product UI on http://127.0.0.1:5173 (start `make dev` first)

streamlit: ## Run the legacy Streamlit admin UI on http://127.0.0.1:8501
	.venv/bin/streamlit run frontend/app.py --server.port 8501 --server.address 127.0.0.1 --browser.gatherUsageStats false

test: ## Run the test suite (uses the mindweave_test database)
	.venv/bin/pytest

test-cov: ## Run tests with a coverage report
	.venv/bin/pytest --cov=mindweave --cov-report=term-missing

lint: ## Check formatting and lint rules (Ruff)
	.venv/bin/ruff check mindweave tests frontend
	.venv/bin/ruff format --check mindweave tests frontend

format: ## Auto-fix and format with Ruff
	.venv/bin/ruff check --fix mindweave tests frontend
	.venv/bin/ruff format mindweave tests frontend

typecheck: ## Strict type-check with mypy
	.venv/bin/mypy

check: lint typecheck test ## Run lint, typecheck and tests

compose-config: ## Validate deployment/compose.yaml
	$(COMPOSE) config --quiet && echo "compose file is valid"

compose-up: ## Run the containerised stack (needs Docker; not the 8 GB default)
	$(COMPOSE) up --build -d

compose-down: ## Stop the containerised stack
	$(COMPOSE) down

clean: ## Remove caches and build artefacts (keeps .venv, .env, var/, .tools/)
	find . -type d -name "__pycache__" -not -path "./.venv/*" -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov build dist *.egg-info
