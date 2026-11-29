# DocAudit: one place for the everyday commands. `make` (or `make help`) lists them.
#
# Needs GNU make and a POSIX shell: Linux, macOS, WSL, or Git Bash on Windows
# (`winget install ezwinports.make`). Every target is a thin wrapper, so the commands in
# README.md work just as well without make.
#
# CI (.github/workflows/ci.yml) calls these same targets, so "green locally" means the
# same thing as "green in CI".

SHELL := /bin/sh
.DEFAULT_GOAL := help

# Docker Compose, with the root .env when there is one (compose fails on a missing
# --env-file, and every setting has a default).
COMPOSE := docker compose $(if $(wildcard .env),--env-file .env) -f infra/docker-compose.yml
BACKEND := cd backend &&
FRONTEND := cd frontend &&

# Extra pytest arguments, e.g. `make backend-test PYTEST_ARGS="-x -k upload"`.
PYTEST_ARGS ?=

.PHONY: help env install backend-install frontend-install \
	up down restart ps logs db migrate user \
	test backend-test frontend-test test-all test-report \
	lint backend-lint frontend-lint format build frontend-build \
	eval eval-claude schema gen-api clean

help: ## List the targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- setup -------------------------------------------------------------------------------

env: ## Create .env from .env.example (never overwrites an existing .env)
	@if [ -f .env ]; then echo ".env exists: left as is"; \
	else cp .env.example .env && echo "created .env: set ANTHROPIC_API_KEY and JWT_SECRET"; fi

install: backend-install frontend-install ## Install backend (uv) and frontend (npm) dependencies

backend-install:
	$(BACKEND) uv sync --locked

frontend-install:
	$(FRONTEND) npm ci

# --- Docker stack ------------------------------------------------------------------------

up: ## Build and start everything (web :3000, api :8000, flower :5555)
	$(COMPOSE) up -d --build

down: ## Stop the stack (data is kept; `docker compose ... down -v` wipes it)
	$(COMPOSE) down

restart: ## Restart the api and worker (after a code change, use `make up`)
	$(COMPOSE) restart api worker

ps: ## Show the containers and their health
	$(COMPOSE) ps

logs: ## Follow the api and worker logs
	$(COMPOSE) logs -f --tail=100 api worker

db: ## Start only Postgres and Redis (to run the api/worker on this machine)
	$(COMPOSE) up -d postgres redis

migrate: ## Apply database migrations (alembic upgrade head)
	$(COMPOSE) run --rm migrate

user: ## Create a login: make user EMAIL=you@example.com ROLE=admin (asks for the password)
	@test -n "$(EMAIL)" || { echo "usage: make user EMAIL=you@example.com [ROLE=admin|reviewer|viewer]"; exit 2; }
	$(COMPOSE) exec api python -m app.cli create-user --email "$(EMAIL)" --role "$(or $(ROLE),reviewer)"

# --- quality -----------------------------------------------------------------------------

test: backend-test frontend-test ## Fast tests: backend (no slow, no real LLM calls) + frontend

backend-test: ## Backend tests; Postgres must be up (`make db`, or TEST_DATABASE_URL)
	$(BACKEND) uv run pytest -m "not slow and not live_llm" $(PYTEST_ARGS)

frontend-test:
	$(FRONTEND) npm test

test-all: ## Every backend test except real LLM calls (includes slow ones)
	$(BACKEND) uv run pytest -m "not live_llm" $(PYTEST_ARGS)

test-report: ## All tests with coverage -> docs/test-results/ (summary, badges, JUnit XML)
	$(BACKEND) uv run pytest -m "not live_llm" -q --junitxml=test-results/backend-junit.xml 	  --cov --cov-report=term --cov-report=json:test-results/coverage.json
	$(FRONTEND) npx vitest run --coverage --reporter=default --reporter=junit 	  --outputFile.junit=test-results/frontend-junit.xml
	$(BACKEND) uv run python ../scripts/test_report.py

lint: backend-lint frontend-lint ## ruff + mypy + eslint + tsc

backend-lint:
	$(BACKEND) uv run ruff check app tests ../eval ../scripts
	$(BACKEND) uv run ruff format --check app tests ../eval ../scripts
	$(BACKEND) uv run mypy

frontend-lint:
	$(FRONTEND) npm run lint
	$(FRONTEND) npm run typecheck

format: ## Auto-fix: ruff format + safe ruff fixes
	$(BACKEND) uv run ruff format app tests ../eval ../scripts
	$(BACKEND) uv run ruff check --fix app tests ../eval ../scripts

build: frontend-build ## Production build of the frontend (the backend has no build step)

frontend-build:
	$(FRONTEND) npm run build

# --- evaluation --------------------------------------------------------------------------

eval: ## Free evaluation: generate the dataset, run it with the rules baseline (no LLM)
	$(BACKEND) uv run python ../eval/generate_dataset.py
	$(BACKEND) uv run python ../eval/run_eval.py --llm rules

eval-claude: ## Real evaluation with Claude: COSTS MONEY. make eval-claude CONFIRM=yes
	@test "$(CONFIRM)" = "yes" || { echo "This makes ~100 billed Claude API calls. Run: make eval-claude CONFIRM=yes"; exit 2; }
	$(BACKEND) uv run python ../eval/generate_dataset.py
	$(BACKEND) uv run python ../eval/run_eval.py --llm claude --yes

# --- misc --------------------------------------------------------------------------------

schema: ## Regenerate docs/schema.sql from the migrated database (run `make migrate` first)
	@{ printf '%s\n' \
	  '-- DocAudit database schema (PostgreSQL 16 + pgvector, pg_trgm, citext).' \
	  '-- GENERATED by `make schema` (pg_dump --schema-only of a database at alembic head).' \
	  '-- For reading and review: the database is created and changed by the Alembic' \
	  '-- migrations in backend/app/db/alembic/versions/, never by this file.' \
	  '-- Diagram and table notes: docs/architecture.md, DESIGN.md.'; \
	  $(COMPOSE) exec -T postgres sh -c 'pg_dump -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" \
	    --schema-only --no-owner --no-privileges --no-comments -T alembic_version' \
	  | sed -E -e '/^[\\](un)?restrict /d' -e '/^SET /d' -e '/^SELECT pg_catalog\.set_config/d' \
	    -e '/^-- (Dumped|PostgreSQL database dump)/d' \
	  | awk '{ l[NR] = $$0 } END { for (i = 1; i <= NR; i++) \
	      if (!(l[i] == "--" && (l[i-1] == "--" || l[i+1] == "--"))) print l[i] }' \
	  | cat -s; } > docs/schema.sql.tmp
	@# A failed pg_dump (Docker down...) must not replace the file with just the header.
	@if grep -q '^CREATE TABLE' docs/schema.sql.tmp; then mv docs/schema.sql.tmp docs/schema.sql; \
	  echo "wrote docs/schema.sql"; else rm -f docs/schema.sql.tmp; \
	  echo "pg_dump failed: is the stack up and migrated (make up)?"; exit 1; fi

gen-api: ## Regenerate frontend API types from the running api's OpenAPI schema
	$(FRONTEND) npm run gen:api

clean: ## Delete caches and build output (not data, not dependencies)
	rm -rf backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache frontend/.next
	find backend eval -name __pycache__ -type d -prune -exec rm -rf {} +
