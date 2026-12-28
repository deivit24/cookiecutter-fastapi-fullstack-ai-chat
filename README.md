# cookiecutter-fastapi-fullstack-ai-chat

A [cookiecutter](https://github.com/cookiecutter/cookiecutter) template for a production-ready,
**provider-agnostic AI chat app**: FastAPI, LiteLLM, pgvector, Celery and React, in the spirit of
[cookiecutter-django](https://github.com/cookiecutter/cookiecutter-django). It talks to a
LiteLLM proxy you already run (or calls the providers directly); it adds no LLM container.

```bash
cookiecutter https://github.com/deivit24/cookiecutter-fastapi-fullstack-ai-chat
cd my_fastapi_project
# paste your LiteLLM key into .envs/.local/.llm if you skipped the prompt
make dev
make create-superuser username=admin password=change-me-please
```

## What you get

| Area | Choice |
|---|---|
| API | FastAPI, fully async |
| Database | PostgreSQL with pgvector, SQLModel (async, asyncpg), Alembic migrations |
| Auth | Built-in JWT auth (PyJWT + pwdlib/argon2): registration, email verification, login by username or email, rotating refresh tokens with reuse detection, logout, password reset, change password, Redis rate limiting |
| Background jobs | Celery worker + beat on Redis, optional Flower dashboard |
| Files | S3 via boto3: MinIO locally, AWS S3 (or any S3-compatible store) in production; presigned URLs |
| Email | Sent through Celery; Mailpit catches every email locally |
| LLM | Every call through one LiteLLM wrapper (`app/core/llm.py`): your proxy (model aliases, spend per user, budgets and fallbacks stay in the proxy), or providers directly. `/models` for the model menu, `/health/llm` after deploys. Errors become clean 429/413/502/503 responses |
| AI chat | Streamed replies (SSE over POST) with stop, edit and regenerate branches, rolling summaries of long chats, titles, export (Markdown/JSON), feedback, per-reply tokens, cost and latency, per-user rate limit |
| Knowledge base | Workspaces with members, roles and invites; documents uploaded straight to S3, then parsed, chunked and embedded by their own Celery worker into pgvector; vector or hybrid search, optional reranker and question rewriting, cited answers. `make reembed` switches the embedding model (migration included), `make reindex` reprocesses a workspace |
| Frontend (optional) | React + Vite + TypeScript: chat with branches, citation chips and code highlighting; conversation search, pin, rename, archive; workspaces, members and documents; login, sign-up, email verification, password reset. Pages and the highlighter load on demand |
| Local dev | `make dev`: one command, hot reload everywhere, auto-migrate, and a demo user and workspace whose document goes through the real ingest pipeline |
| Production | Docker Compose + Traefik with automatic Let's Encrypt HTTPS, or `compose.coolify.yml` for a [Coolify](https://coolify.io) server (Coolify's proxy, generated secrets, bundled MinIO, email through an SMTP provider); separate `worker` (default, llm queues) and `worker-ingest` |
| Quality | pytest suite that runs unchanged against all three code structures and never reaches a real LLM, plus `make test-live`, a smoke suite for your real endpoint; ruff, mypy, uv |
| CI (optional) | GitHub Actions or GitLab CI: lint + type-check, tests on pgvector, frontend build; no job can reach an LLM |

## Options

| Option | Values | |
|---|---|---|
| `project_name` | free text | |
| `project_slug` | derived | Python-safe name used for the database, images... |
| `project_structure` | `layered` · `flat` · `domain_driven` | How the backend code is organized (see below). |
| `use_react_frontend` | `y` · `n` | `n` gives an API-only project. |
| `use_flower` | `y` · `n` | Celery monitoring UI. |
| `ci_tool` | `github` · `gitlab` · `none` | Pipeline that lints and runs the tests. |
| `python_version` | `3.14` · `3.13` | |
| `postgres_version` | `17` · `16` | |
| `litellm_base_url` | URL or blank | Your LiteLLM proxy (`LLM_API_BASE`); blank calls providers directly. `localhost` is rewritten to `host.docker.internal` for the containers. The API key is asked for after generation (or read from `LITELLM_API_KEY`), written only to the git-ignored `.envs/.local/.llm`, and never stored in the replay file. |
| `default_chat_model`, `title_model` | model names | Proxy aliases (or LiteLLM names in direct mode): the chat model, and the cheap one for titles, summaries and question rewriting. |
| `embedding_model`, `embedding_dimensions` | model name, integer | Must match. Over 2000 dimensions the column is `halfvec`. Change both later with `make reembed`. |
| `detect_embedding_dimensions` | `y` · `n` | After generating, list the endpoint's models and measure the embedding size; a mismatch is fixed in the env files and the migration. Never fatal (5 s timeout). |
| `use_hybrid_search` | `y` · `n` | Fuse vector search with Postgres full-text search (`RAG_HYBRID_SEARCH`). |
| `use_reranker`, `rerank_model` | `n` · `y`, model name | Rerank retrieved passages through the proxy's `/v1/rerank` (`RERANK_MODEL`). |
| `max_upload_mb` | integer | Document upload limit (`MAX_UPLOAD_MB`). |
| `domain_name`, `author_*` | | Used for Traefik routes, Let's Encrypt and email defaults. Coolify generates its own domains. |

### Code structures

All three share `app/core/` (config, db, security, email, storage, Celery, rate limiting, and the
LLM, chunking, extraction, SSE and vector-type modules), `main.py`, `cli.py`, `reembed.py`,
`worker.py`, Alembic and the test-suite. They differ only in how the business code is arranged:

```
layered                     flat                  domain_driven
app/api/routes/*.py         app/routes.py         app/domains/auth/{models,schemas,repository,service,router,tasks}.py
app/api/deps.py             app/deps.py           app/domains/{users,workspaces,documents,chat,llm}/...
app/services/*.py           app/services.py
app/repositories/*.py       app/repositories.py
app/models/*.py             app/models.py
app/schemas/*.py            app/schemas.py
app/tasks/*.py              app/tasks.py
```

Each structure provides `app/wiring.py`, a small contract (`api_router`, `create_superuser`,
`seed_database`) that the shared code imports. That contract is why the shared code works with all three.

## Working on this template

```
cookiecutter.json
hooks/                      pre-gen validation; post-gen installs the chosen structure, fills secrets, runs uv lock
scripts/sync_structures.py  generates flat + domain_driven from layered
{{cookiecutter.project_slug}}/
├── backend/
│   ├── app/                shared code (core/, main.py, cli.py, worker.py)
│   └── _structures/        layered (source of truth), flat, domain_driven
└── ...
```

**Only edit business code in `_structures/layered/`**, then regenerate the other two:

```bash
uv run --with ruff python scripts/sync_structures.py
```

The script maps each layered file to its flat / domain-driven location, rewrites the imports
(with `ast`), merges files for the flat layout, and runs ruff to sort and check the result. When you
add a new layered file, add it to `MAPPING` in the script.

### Testing the template

Generate a project for each structure and run its checks (stop other stacks that use the same
ports first, or change the ports in the generated `.env`):

```bash
cookiecutter --no-input . project_structure=domain_driven detect_embedding_dimensions=n -o /tmp/gen
cd /tmp/gen/my_fastapi_project
make dev && make test && make lint && make typecheck
docker compose exec -T api alembic check
(cd frontend && npm ci && npm run build)
docker compose -f compose.prod.yml config -q && docker compose -f compose.prod.yml build
docker compose -f compose.coolify.yml config -q   # warns about the SERVICE_* variables Coolify fills in
make clean
```

The test-suite mocks every LLM call. To click through the app, point `LLM_API_BASE` in
`.envs/.local/.backend` at a real proxy or at any OpenAI-compatible fake server (it needs
`/v1/models`, `/v1/embeddings`, `/v1/chat/completions` with streaming, and `/v1/rerank` if the
reranker is on), then `docker compose up -d` and `make test-live`.

## Notes

- **MinIO image:** MinIO stopped publishing community images to Docker Hub in 2025. The local
  stack uses Chainguard's free `cgr.dev/chainguard/minio` build. Override it with
  `MINIO_IMAGE=...` in `.env`.
- **Coolify:** `compose.coolify.yml` is rendered for every option set, like the other compose
  files: without the frontend, `api` gets the public domain; without Flower, its service and
  `FLOWER_BASIC_AUTH` are left out. The generated README's "Deploying with Coolify" section walks
  through the setup and the usual problems.
- **Tokens in the React app** are kept in `localStorage` for simplicity. For stricter XSS protection,
  move the refresh token to an HttpOnly cookie.
