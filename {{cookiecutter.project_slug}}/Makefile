# Run `make` (or `make help`) to see every command.
# Host ports live in .env (shared with docker compose). Defaults below.
-include .env
API_PORT ?= 8000
FRONTEND_PORT ?= 5173
MAILPIT_PORT ?= 8025
MINIO_CONSOLE_PORT ?= 9001
FLOWER_PORT ?= 5555

COMPOSE := docker compose
PROD    := docker compose -f compose.prod.yml
API     := $(COMPOSE) exec -T api

.DEFAULT_GOAL := help
.PHONY: help dev up down restart logs ps shell dbshell migrate makemigrations seed \
        create-superuser reindex reembed test test-live lint format typecheck lock clean \
        prod-up prod-down prod-logs prod-create-superuser

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# ---- Local development -------------------------------------------------------------

dev: ## Build & start everything (migrates + seeds automatically)
	@# --renew-anon-volumes: the frontend's node_modules volume is refreshed from the image, so a
	@# dependency added to package.json since the last `make dev` is there.
	$(COMPOSE) up -d --build --wait --renew-anon-volumes
	@echo ""
	@echo "  API docs     http://localhost:$(API_PORT)/api/docs"
{%- if cookiecutter.use_react_frontend == "y" %}
	@echo "  Frontend     http://localhost:$(FRONTEND_PORT)"
{%- endif %}
	@echo "  LLM          {{ cookiecutter.litellm_base_url.strip().rstrip('/') or 'direct provider calls (no proxy)' }}"
	@echo "  Mailpit      http://localhost:$(MAILPIT_PORT)"
	@echo "  MinIO        http://localhost:$(MINIO_CONSOLE_PORT)   (minio / minio-local-password)"
{%- if cookiecutter.use_flower == "y" %}
	@echo "  Flower       http://localhost:$(FLOWER_PORT)"
{%- endif %}
	@echo ""
	@echo "  Next: make create-superuser username=admin password=change-me-please"

up: ## Start everything without rebuilding
	$(COMPOSE) up -d --wait

down: ## Stop everything (data is kept)
	$(COMPOSE) down

restart: ## Restart the app containers (API, workers, beat)
	$(COMPOSE) restart api worker worker-ingest beat

logs: ## Follow logs: make logs [s=api]
	$(COMPOSE) logs -f --tail=100 $(s)

ps: ## Show running containers
	$(COMPOSE) ps

shell: ## Open a shell in the API container
	$(COMPOSE) exec api bash

dbshell: ## Open psql
	$(COMPOSE) exec postgres sh -c 'psql -U $$POSTGRES_USER -d $$POSTGRES_DB'

# ---- Database ------------------------------------------------------------------------

migrate: ## Apply database migrations
	$(API) alembic upgrade head

makemigrations: ## Create a migration from model changes: make makemigrations m="add phone"
	@test -n "$(m)" || (echo 'usage: make makemigrations m="what changed"'; exit 1)
	$(API) alembic revision --autogenerate -m "$(m)"

seed: ## Insert demo data: the demo user, workspace and 100 users (idempotent)
	$(API) python -m app.cli seed

create-superuser: ## make create-superuser username=admin password=secret [email=a@b.com]
	@test -n "$(username)" -a -n "$(password)" || \
		(echo "usage: make create-superuser username=admin password=secret [email=you@example.com]"; exit 1)
	$(API) python -m app.cli create-superuser --username "$(username)" --password "$(password)" $(if $(email),--email "$(email)")

# ---- Knowledge base ------------------------------------------------------------------

reindex: ## Chunk and embed a workspace's documents again: make reindex ws=<workspace id>
	@test -n "$(ws)" || (echo "usage: make reindex ws=<workspace id>"; exit 1)
	$(API) python -m app.cli reindex --workspace "$(ws)"

reembed: ## Switch the embedding model and re-embed everything: make reembed model=… dims=…
	@test -n "$(model)" -a -n "$(dims)" || \
		(echo "usage: make reembed model=text-embedding-3-large dims=1536"; exit 1)
	@# 1. A migration that resizes the vector column, if the size changes.
	$(API) python -m app.cli reembed --prepare --model "$(model)" --dimensions "$(dims)"
	@# 2. The new settings. Compose recreates the containers, and prestart runs the migration.
	sed -i.bak -e 's|^LLM_EMBEDDING_MODEL=.*|LLM_EMBEDDING_MODEL=$(model)|' \
		-e 's|^EMBEDDING_DIMENSIONS=.*|EMBEDDING_DIMENSIONS=$(dims)|' .envs/.local/.backend
	rm -f .envs/.local/.backend.bak
	$(COMPOSE) up -d --wait
	@# 3. Check the model's size, then queue every stale document.
	$(API) python -m app.cli reembed --model "$(model)" --dimensions "$(dims)"
	@echo ""
	@echo "  Commit any new file in backend/alembic/versions/, and set the same two values"
	@echo "  in .envs/.production/.backend before deploying (see 'Connecting LiteLLM')."

# ---- Quality -------------------------------------------------------------------------

test: ## Run the test-suite: make test [args="-k auth -x"]
	$(API) pytest $(args)

test-live: ## Smoke-test the real LLM at LLM_API_BASE (skipped when it isn't set)
	$(API) pytest tests_live $(args)

lint: ## Lint & check formatting
	$(API) ruff check .
	$(API) ruff format --check .

format: ## Auto-fix lint issues and format code
	$(API) ruff check --fix .
	$(API) ruff format .

typecheck: ## Run mypy
	$(API) mypy app

lock: ## Re-lock Python dependencies after editing pyproject.toml
	$(COMPOSE) run --rm --no-deps -e UV_PROJECT_ENVIRONMENT=/tmp/venv api uv lock

clean: ## Stop everything AND delete all local data (database, files)
	$(COMPOSE) down -v --remove-orphans

# ---- Production (run on the server) ----------------------------------------------------

prod-up: ## Build & start the production stack
	$(PROD) up -d --build --wait

prod-down: ## Stop the production stack
	$(PROD) down

prod-logs: ## Follow production logs: make prod-logs [s=api]
	$(PROD) logs -f --tail=100 $(s)

prod-create-superuser: ## make prod-create-superuser username=admin password=secret email=a@b.com
	@test -n "$(username)" -a -n "$(password)" || \
		(echo "usage: make prod-create-superuser username=admin password=secret email=you@example.com"; exit 1)
	$(PROD) exec -T api python -m app.cli create-superuser --username "$(username)" --password "$(password)" $(if $(email),--email "$(email)")
