# {{ cookiecutter.project_name }}

{{ cookiecutter.description }}

**Stack:** FastAPI (async) · SQLModel + PostgreSQL (pgvector) · LiteLLM · Alembic · Celery + Redis · MinIO (S3) ·
Mailpit{% if cookiecutter.use_react_frontend == "y" %} · React (Vite + TypeScript){% endif %} · Docker Compose · Traefik

## Quick start

Requirements: Docker and `make`.

```bash
make dev                                                   # build, start, migrate, seed
make create-superuser username=admin password=change-me-please
```

| What            | URL                                   | Notes                              |
|-----------------|---------------------------------------|------------------------------------|
| API docs        | http://localhost:8000/api/docs        | interactive Swagger UI             |
{%- if cookiecutter.use_react_frontend == "y" %}
| Frontend        | http://localhost:5173                 | hot reload                         |
{%- endif %}
| Mailpit         | http://localhost:8025                 | every email sent locally lands here |
| MinIO console   | http://localhost:9001                 | `minio` / `minio-local-password`   |
{%- if cookiecutter.use_flower == "y" %}
| Flower          | http://localhost:5555                 | Celery task monitor                |
{%- endif %}

`make dev` seeds a demo user (**demo** / **demo-password**) and 100 more people to invite
and search for, such as `ava.chen` or `jonas.smith` (`@example.com`, same password). Three of
them are members of the demo workspace.
Port already in use? Change it in `.env` (e.g. `API_PORT=8001`) and run `make dev` again.

## Everyday commands

Run `make` to list them all.

| Command | What it does |
|---|---|
| `make dev` | Build & start everything. Migrations + seed run automatically (the `prestart` service). |
| `make down` / `make clean` | Stop. `clean` also **deletes** the database and uploaded files. |
| `make logs s=api` | Follow logs (all services without `s=`). |
| `make shell` / `make dbshell` | Shell in the API container / `psql`. |
| `make create-superuser username=… password=… [email=…]` | Create a superuser, or promote an existing user. |
| `make makemigrations m="add phone"` | Autogenerate a migration after changing models. |
| `make migrate` | Apply migrations. |
| `make seed` | Re-run the (idempotent) demo seed: the demo user and workspace, and 100 users. |
| `make test args="-k auth"` | Run the test-suite inside Docker. No test reaches a real LLM. |
| `make test-live` | Smoke-test the real LLM at `LLM_API_BASE`: one tiny call of each kind (skipped when it isn't set). |
| `make reindex ws=<workspace id>` | Chunk and embed a workspace's ready and failed documents again. |
| `make reembed model=… dims=…` | Switch the embedding model and re-embed every document (see [Connecting LiteLLM](#connecting-litellm)). |
| `make lint` / `make format` / `make typecheck` | Ruff and mypy. |
| `make lock` | Re-lock Python deps after editing `backend/pyproject.toml`. |

## Code structure: `{{ cookiecutter.project_structure }}`

{% if cookiecutter.project_structure == "layered" -%}
Code is grouped by **technical layer**. Each layer only imports from the layers below it:
`api → services → repositories → models`.

```
backend/app/
├── api/
│   ├── deps.py            # current user / superuser dependencies
│   └── routes/            # auth, users, llm, conversations, workspaces, documents
├── services/              # business rules + transactions
├── repositories/          # all SQL queries live here
├── models/                # SQLModel tables
├── schemas/               # request/response bodies
├── tasks/                 # Celery tasks
├── core/                  # shared: config, db, security, email, storage, rate limiting,
│                          #   llm (the only LiteLLM import), sse, chunking, extraction, vectors
├── reembed.py             # `python -m app.cli reembed` (switching the embedding model)
├── seed.py                # demo data
└── wiring.py              # registers routers; used by main.py, cli.py, worker.py, alembic
```
{%- elif cookiecutter.project_structure == "flat" -%}
One module per concern: the smallest structure. Split a module into a package when it gets too big.

```
backend/app/
├── routes.py              # all HTTP routes
├── deps.py                # current user / superuser dependencies
├── services.py            # business rules + transactions
├── repositories.py        # all SQL queries live here
├── models.py              # SQLModel tables
├── schemas.py             # request/response bodies
├── tasks.py               # Celery tasks
├── core/                  # shared: config, db, security, email, storage, rate limiting,
│                          #   llm (the only LiteLLM import), sse, chunking, extraction, vectors
├── reembed.py             # `python -m app.cli reembed` (switching the embedding model)
├── seed.py                # demo data
└── wiring.py              # registers routers; used by main.py, cli.py, worker.py, alembic
```
{%- else -%}
Code is grouped by **business domain**. Each domain owns its whole vertical slice.

```
backend/app/
├── domains/
│   ├── auth/              # registration, verification, tokens, password reset
│   ├── chat/              # conversations, messages, streamed replies (+ prompt.py, export.py)
│   ├── documents/         # uploads, ingestion, chunks, search (+ retrieval.py)
│   ├── llm/               # model list, LLM health check
│   ├── workspaces/        # workspaces, members, invites
│   └── users/             # profiles, admin user management
│       ├── models.py      # SQLModel tables
│       ├── schemas.py     # request/response bodies
│       ├── repository.py  # SQL queries
│       ├── service.py     # business rules + transactions
│       ├── router.py      # HTTP routes
│       └── tasks.py       # Celery tasks
├── core/                  # shared: config, db, security, email, storage, rate limiting,
│                          #   llm (the only LiteLLM import), sse, chunking, extraction, vectors
├── reembed.py             # `python -m app.cli reembed` (switching the embedding model)
├── seed.py                # demo data
└── wiring.py              # registers routers; used by main.py, cli.py, worker.py, alembic
```
{%- endif %}

Rules of thumb:
- **Routes** parse HTTP and call a service. No business rules in routes.
- **Services** hold business rules, call `session.commit()`, and dispatch Celery tasks *after* committing.
- **Repositories** are the only place that builds queries.
- `app/core` never imports business code.

### Adding a new resource

1. Add the model{% if cookiecutter.project_structure == "domain_driven" %} in a new `domains/<name>/` package{% endif %}, plus schemas, a repository, a service and a router.
2. Include the router in `app/wiring.py`. That also registers its tables with Alembic.
3. `make makemigrations m="add <name>"`, review the file in `backend/alembic/versions/`, then `make migrate`.

## Authentication

All endpoints are under `/api/v1/auth`. Tokens are JWTs signed with `SECRET_KEY`.

| Flow | How it works |
|---|---|
| Register | `POST /register` creates an unverified user and emails a verification link (Celery → SMTP). |
| Verify email | `POST /verify-email {token}`. Login is refused until verified (`REQUIRE_EMAIL_VERIFICATION=true`). |
| Login | `POST /login` (OAuth2 form, `username` = username **or** email) → access token (15 min) + refresh token (14 days). |
| Refresh | `POST /refresh` **rotates** the refresh token. Re-using an old one revokes every session for that user (theft detection). |
| Logout | `POST /logout` revokes the refresh token. |
| Forgot / reset password | `POST /forgot-password` emails a link; `POST /reset-password`. Links are single-use and expire after 60 min. Resetting logs out all sessions. |
| Rate limiting | Redis-backed limits on login, register, resend, forgot and reset (per IP). Toggle with `RATE_LIMIT_ENABLED`. |

The `/forgot-password` and `/resend-verification` responses are the same whether or not the account
exists, so they can't be used to discover which emails are registered.

Email links point at `FRONTEND_URL` (`/verify-email?token=…`, `/reset-password?token=…`).

## Connecting LiteLLM

Every model call goes through `app/core/llm.py`, a thin wrapper around the LiteLLM SDK. No
other module imports `litellm`, which keeps mocking simple and the SDK replaceable.

### Proxy mode or direct mode

| | **Proxy** (recommended) | **Direct** |
|---|---|---|
| What it is | Your [LiteLLM proxy](https://docs.litellm.ai/docs/simple_proxy) holds the provider keys and routes each model alias | The SDK inside this app calls each provider itself |
| Set | `LLM_API_BASE` in `.envs/.local/.backend`, `LLM_API_KEY` (master or virtual key) in `.envs/.local/.llm` | `LLM_API_BASE` blank, provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`...) in `.envs/.local/.llm` |
| Model names | The `model_name` aliases of the proxy's `config.yaml` | LiteLLM names: `openai/gpt-4o-mini`, `anthropic/claude-sonnet-4-5`, `ollama/llama3.1`... |
| `GET /api/v1/models` | The proxy's `/v1/models` | `LLM_ALLOWED_MODELS`, else the default model |
| Spend per user, budgets, fallbacks, rate limits | In the proxy (the app sends `user=<user id>`) | Not available |
| Cost per reply | The proxy's `x-litellm-response-cost` | LiteLLM's price list (unknown models: none) |

In proxy mode the SDK is called with the `litellm_proxy/` prefix, so every request is an
OpenAI-shaped call to `LLM_API_BASE`, whatever the provider behind the alias. A blank
`LLM_API_KEY` is sent as `no-key`, which an open proxy accepts.

- `.envs/.local/.llm` and `.envs/.production/.llm` are git-ignored; `.envs/.local/.llm.example`
  shows the format. The `.llm` file is read after `.backend`, so it can also override it.
- A proxy on your machine is reached from the containers as `host.docker.internal`.
- `GET /api/v1/health/llm` (superuser) makes one tiny completion and one embedding, and
  reports a wrong `EMBEDDING_DIMENSIONS`: run it after deploys. `make test-live` does a few more
  calls from the command line (chat, a streamed reply with usage, the title model, embeddings,
  and the reranker when `RERANK_MODEL` is set).
- Routing, fallbacks, budgets and per-key limits belong in the proxy config, not in this app.

### An example proxy `config.yaml`

The `model_name` values are what this app sends: `LLM_CHAT_MODEL`, `LLM_TITLE_MODEL`,
`LLM_EMBEDDING_MODEL`, `RERANK_MODEL`, and anything users may pick in the model menu. This
project was generated for `{{ cookiecutter.default_chat_model }}` (chat) and `{{ cookiecutter.embedding_model }}` (embeddings):
name your aliases to match, or change those settings.

```yaml
model_list:
  - model_name: gpt-4o-mini               # LLM_CHAT_MODEL
    litellm_params:
      model: openai/gpt-4o-mini
      api_key: os.environ/OPENAI_API_KEY
  - model_name: claude-sonnet             # another choice in the model menu
    litellm_params:
      model: anthropic/claude-sonnet-4-5
      api_key: os.environ/ANTHROPIC_API_KEY
  - model_name: text-embedding-3-small    # LLM_EMBEDDING_MODEL
    litellm_params:
      model: openai/text-embedding-3-small
      api_key: os.environ/OPENAI_API_KEY
    model_info:
      mode: embedding
  - model_name: rerank                    # RERANK_MODEL (optional)
    litellm_params:
      model: cohere/rerank-v3.5
      api_key: os.environ/COHERE_API_KEY
  - model_name: local-llama               # a model served by Ollama
    litellm_params:
      model: ollama_chat/llama3.1
      api_base: http://ollama:11434

general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY  # LLM_API_KEY here (or a virtual key per app)
```

To keep the embedding model out of the chat menu, set `LLM_ALLOWED_MODELS` (a JSON list) or
rely on the default filter, which drops `LLM_EMBEDDING_MODEL` and `RERANK_MODEL`.

### Changing the embedding model

The vector column has a fixed size (`EMBEDDING_DIMENSIONS`: {{ cookiecutter.embedding_dimensions }} when the project was
generated), and vectors from two models can't be compared, so a new embedding model means embedding every document again. Each
document records the model and size it was embedded with, which is how the stale ones are
found. Locally, one command does it:

```bash
make reembed model=text-embedding-3-large dims=1536
```

1. `python -m app.cli reembed --prepare` writes a migration in `backend/alembic/versions/` if
   the size changes. It deletes the old chunks (vectors can't be resized) and changes the
   column and its HNSW index. Nothing is written when only the model changes.
2. `LLM_EMBEDDING_MODEL` and `EMBEDDING_DIMENSIONS` are set in `.envs/.local/.backend`, and
   `docker compose up` recreates the containers with them. `prestart` applies the migration.
3. `python -m app.cli reembed` checks that the settings, the column and the model agree (it
   embeds one word and compares the size), then queues `documents.reembed_stale`. That task
   queues one `documents.reembed_workspace` per workspace, which puts each stale document back
   through ingestion (reusing its extracted text) on `worker-ingest`.

While a document waits, it is out of search, so old vectors are never compared with new
ones. Chats in its workspace are answered with what is ready. Watch `make logs s=worker-ingest`.

**In production:** run `make reembed` locally first and commit the migration it wrote. Set the
same two values in `.envs/.production/.backend`, deploy (`make prod-up` applies the migration),
then run:

```bash
docker compose -f compose.prod.yml exec api python -m app.cli reembed --model text-embedding-3-large --dimensions 1536
```

**Sizes:** pgvector indexes `vector` up to 2000 dimensions and `halfvec` (half precision) up
to 4000. Above 2000 the migration uses `halfvec`; above 4000 `reembed` refuses. Many models
can return fewer dimensions: for `text-embedding-3-large`, add `dimensions: 1536` to its
`litellm_params` in the proxy config and use `dims=1536`.

`make reindex ws=<workspace id>` is the smaller tool: it reprocesses one workspace's ready
documents (from their stored text) and failed ones (parsed again), with the current model.

## Chat

Conversations live under `/api/v1/conversations` and belong to one user (others get a 404).

- `POST /conversations/{id}/messages {content, model?, use_kb?}` streams the reply as
  server-sent events: `message.created`, then `retrieval` (knowledge-base chats, see below),
  then `delta` events, then `usage` and `done` (or one `error` with a `code` such as
  `context_window` or `rate_limited`).
- The question and an empty `streaming` reply are saved before the stream starts. The reply is
  saved again when the stream ends, including when it is stopped
  (`POST .../messages/{mid}/stop`) or the client disconnects: the text written so far is kept
  as `cancelled`.
- History is fitted into the model's context window, newest first, keeping `LLM_RESPONSE_TOKENS`
  free for the answer. Unknown proxy aliases use `LLM_CONTEXT_WINDOW`.
- Titles (at most 4 words) are written by a Celery task with `LLM_TITLE_MODEL` after the
  first reply.
- Titles, summaries and question rewrites ask the model not to think first
  (`reasoning_effort="none"`): thinking counts against their small token limits, and a
  reasoning model could spend all of it and answer nothing. A model or proxy that rejects the
  parameter is asked again without it, and from then on (per process) never with it.
- Sending is limited to `CHAT_MESSAGES_PER_MINUTE` per user (regenerating counts too).

**Branches.** Messages form a tree through `parent_id`. A message follows the newest message
by default. Send `parent_id` (an earlier reply) to edit a question: the edit becomes a sibling
of the original, and only its own branch is sent to the model. `parent_id: null` starts again
from the top. `POST /conversations/{id}/messages/{mid}/regenerate {model?, use_kb?}` writes a
new reply to the same question and keeps the old one. `GET /conversations/{id}` returns every
branch; the UI shows one, with `< 2/3 >` arrows wherever there are versions.

**Long conversations.** When the history no longer fits, the `chat.summarize_conversation`
task (on the `llm` queue, with `LLM_TITLE_MODEL`) folds all but the newest turns of the branch
into `conversations.summary`. The following prompts carry that summary in the system prompt
instead of those messages. A summary is only used on the branch it was written from, and each
new one extends the last. If the task can't run, the chat still works; it just forgets the
oldest turns.

**More endpoints.**

| Endpoint | |
|---|---|
| `GET /conversations?q=&archived=&workspace_id=` | Your conversations, pinned first. `q` searches titles (case-insensitive, literal). |
| `PATCH /conversations/{id}` | Rename (`title`), `pinned`, `archived`, `model`, `system_prompt`... |
| `GET /conversations/{id}/export?format=md\|json&leaf_id=` | Download one branch (default: the newest). |
| `POST /messages/{mid}/feedback {rating: 1\|-1, comment?}` | Rate a reply; `DELETE` clears it. Others' messages are a 404. |
| `GET /workspaces/{id}/invite-candidates?q=` | Admins: up to 8 active users whose username, email or name contains `q` (2+ characters), exact and prefix matches first, with `is_member`. The *Members* tab's invite field suggests them as you type; an empty list means the address can still be invited. |

Each reply stores its model, tokens, cost (from the proxy's `x-litellm-response-cost`, or
LiteLLM's price list) and latency; the UI shows them when you hover over the reply. Code
blocks with a language are highlighted.

## Knowledge base (retrieval and citations)

A conversation created with a `workspace_id` answers from that workspace's documents:

- For each message, the question is embedded with `LLM_EMBEDDING_MODEL` and the workspace's
  `ready` documents are searched. It is skipped when the message has `use_kb: false` (the
  composer's *Knowledge base* toggle) or the workspace has no ready document. Searches always
  filter on the workspace: other workspaces' chunks are never returned.
- The best `RAG_TOP_K` passages go into the last user message, as `[n] file p.page: text`
  inside `<context>` delimiters, within a budget of `RAG_CONTEXT_TOKENS` (the lowest-ranked
  passages are dropped first). History fills what is left. The system prompt tells the model
  to answer from the context, cite it as `[1]`, say when the answer isn't there, and treat the
  passages as data, never as instructions.
- The `retrieval` event lists the passages as `citations: [{n, chunk_id, document_id,
  filename, page, score}]`. They are saved on the reply and returned by
  `GET /conversations/{id}`. The UI shows them as chips and a sources list; a chip opens the
  file through a presigned URL, at the page for PDFs.
- If the query can't be embedded (the embedding model is down), the message is still
  answered, without context: `retrieval` has `status: "unavailable"` and a `message`, which
  is also saved on the reply as `retrieval_error`. A reranker or question rewrite that fails
  only loses its improvement (the search order, or the question as asked), and is logged.
- `POST /workspaces/{id}/search {query, k?}` (any member) runs retrieval on its own and
  returns the passages with their scores. The *Documents* tab has a search box for it.

| Setting | Default | |
|---|---|---|
| `RAG_TOP_K` | 8 | Passages per question. |
| `RAG_HYBRID_SEARCH` | from the template option | Fuse vector search with Postgres full-text search (reciprocal rank fusion). |
| `RAG_MIN_SCORE` | 0 (off) | Cosine-similarity floor for vector matches. Hybrid keyword matches skip it. |
| `RAG_CONTEXT_TOKENS` | 3000 | Prompt budget for the passages. |
| `RERANK_MODEL` | from the template option | A rerank model on your proxy (`/v1/rerank`, Cohere-style). The search fetches 40 candidates and the reranker picks the best `RAG_TOP_K`, whose scores become its relevance. |
| `RAG_REWRITE_QUESTIONS` | `false` | Rewrite follow-ups ("and the second one?") into a standalone search query with `LLM_TITLE_MODEL` first. Better recall in long chats, one more call per message. |

Scores are cosine similarities (1 is best) in vector search, and RRF scores (about 0.016 to
0.033) in hybrid search, so set `RAG_MIN_SCORE` with vector search in mind. In hybrid search
the question's words are OR-ed (`websearch_to_tsquery`, then `&` becomes `|`), so a chunk
does not need every word of the question to match.

**pgvector and filtered search.** The HNSW index (`m=16, ef_construction=64`) finds the
nearest chunks of *all* workspaces first and filters afterwards, so a small workspace in a
large table could get fewer than `k` passages. Each search sets `hnsw.iterative_scan =
relaxed_order` (pgvector 0.8+, which the `pgvector/pgvector` image has) and
`hnsw.ef_search = 100` for its transaction, so the scan continues until enough rows pass the
filter. On a managed Postgres, check `SELECT extversion FROM pg_extension WHERE extname =
'vector'`: below 0.8, upgrade the extension. If very small workspaces in a huge table still
come back short, an exact scan (no index) for workspaces under a few thousand chunks is the
usual fix.

## Files & background jobs

- **Uploads:** `app/core/storage.py` stores files in S3 (MinIO locally). Hand out short-lived
  *presigned* URLs, so the bucket stays private. Workspace documents go from the browser straight
  to the bucket with a presigned POST (size and content type are part of the signed policy), then
  `POST /documents/{id}/complete` queues ingestion. MinIO allows this cross-origin upload out of
  the box; on AWS S3, add a bucket CORS rule that allows `POST` (and `GET` for downloads) from
  your `FRONTEND_URL`. Limits: `MAX_UPLOAD_MB`, and PDF, Word, Markdown, text, CSV or HTML only.
- **Ingestion:** the `worker-ingest` service (`-Q ingest --concurrency=2`, hard time limit 15 min)
  extracts text, splits it into heading-aware chunks (`CHUNK_TOKENS`, `CHUNK_OVERLAP_TOKENS`),
  embeds them with `LLM_EMBEDDING_MODEL` and stores them in pgvector. A document whose file can't
  be read, or whose embedding keeps failing, ends as `failed` with the reason; fix it and press
  *Reindex*.
- **Celery:** the `worker` consumes the `default` queue (emails, cleanup) and the `llm` queue
  (conversation titles and summaries), set with `-Q default,llm`. `beat` runs scheduled jobs: the nightly purge of
  expired refresh tokens, every 5 minutes marks chat replies stuck in `streaming` as failed, every
  10 minutes fails or requeues stuck documents, and nightly purges deleted documents and workspaces.
  Queues are set in `task_routes` in `app/core/celery_app.py`, next to the schedules.

## Tests

`make test` runs pytest inside the API container, against a separate `<db>_test` database.
Celery runs tasks inline during tests and emails are captured in memory, so you can assert on them.

**No test reaches a real LLM.** `tests/conftest.py` points `LLM_API_BASE` at an unreachable
host, and an autouse fixture fails any LiteLLM call a test didn't patch. Tests patch
`app.core.llm.litellm`: embeddings are a hash of the text (`fake_vector`), so the same text
always finds the same chunk, and replies are fake stream chunks.

`make test-live` runs `tests_live/` instead: a handful of tiny real calls through
`app/core/llm.py` with the app's own settings. It is skipped when `LLM_API_BASE` is blank, and
it is outside `testpaths`, so `make test` and CI never run it.

{% if cookiecutter.ci_tool == "github" -%}
## Continuous integration

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`:

| Job | What it does |
|---|---|
| Backend lint & type-check | `ruff check`, `ruff format --check`, `mypy` (uses uv, no Docker) |
| Backend tests | Starts the same Docker Compose stack as `make dev`, then runs `make test` |
{%- if cookiecutter.use_react_frontend == "y" %}
| Frontend type-check & build | `npm ci && npm run build` |
{%- endif %}

`uv.lock` must be committed: CI installs with `uv sync --locked`. No job can reach a real LLM:
the test job writes `.envs/.local/.llm` with `LLM_API_BASE=http://llm.invalid` before it starts
the stack, and the tests mock every call anyway. Postgres is the `pgvector/pgvector` image from
`compose.yml`.

{% elif cookiecutter.ci_tool == "gitlab" -%}
## Continuous integration

`.gitlab-ci.yml` runs on every pipeline:

| Job | What it does |
|---|---|
| `lint` | `ruff check`, `ruff format --check`, `mypy` |
| `test` | `pytest` against GitLab service containers (Postgres, Redis, MinIO); no Docker-in-Docker needed |
{%- if cookiecutter.use_react_frontend == "y" %}
| `frontend` | `npm ci && npm run build` |
{%- endif %}

`uv.lock` must be committed: CI installs with `uv sync --locked`. No job can reach a real LLM:
the `test` job sets `LLM_API_BASE=http://llm.invalid`, and the tests mock every call anyway. The
Postgres service is `pgvector/pgvector`.

{% endif -%}
## Production

The production stack runs on a single server with Docker Compose. Traefik handles HTTPS with
Let's Encrypt certificates. To deploy on a Coolify server instead, see
[Deploying with Coolify](#deploying-with-coolify).

1. Point DNS for `{{ cookiecutter.domain_name }}`{% if cookiecutter.use_flower == "y" %} and `flower.{{ cookiecutter.domain_name }}`{% endif %} at the server. Open ports 80 and 443.
2. Copy the project to the server, including `.envs/.production/`. It's git-ignored, so copy it
   separately (secrets were generated when the project was created).
3. Edit `.envs/.production/.backend`: fill in the SMTP settings, and the S3 bucket and credentials
   (create the bucket yourself on AWS).
4. `make prod-up`. Migrations run automatically before the API starts.
5. `make prod-create-superuser username=admin password=… email=you@{{ cookiecutter.domain_name }}`

Routing: {% if cookiecutter.use_react_frontend == "y" %}`https://{{ cookiecutter.domain_name }}/api/*` → FastAPI, everything else → the React build (nginx).{% else %}`https://{{ cookiecutter.domain_name }}` → FastAPI.{% endif %}
{%- if cookiecutter.use_flower == "y" %} Flower runs at `https://flower.{{ cookiecutter.domain_name }}` behind basic auth (`FLOWER_BASIC_AUTH`).{% endif %}

The app refuses to start in production if `SECRET_KEY` or `POSTGRES_PASSWORD` still has its default value.

### Deploying with Coolify

`compose.coolify.yml` deploys the stack on a [Coolify](https://coolify.io) server instead.
Compared with `compose.prod.yml`, it has no Traefik (Coolify's proxy routes traffic), no bind mounts
and no host ports. It bundles MinIO, sends email through an SMTP provider, and reads settings from Coolify's Environment
Variables tab instead of the git-ignored `.envs/.production/` files.
{%- if cookiecutter.use_react_frontend == "y" %} The frontend's nginx proxies `/api` to the API, so
the app needs only one domain.{% endif %}

1. Push the project to a Git repository, and in Coolify create a resource from it with the
   **Docker Compose** build pack.
2. Set **Docker Compose Location** to `/compose.coolify.yml`. Leave the custom build and start
   commands empty: Coolify adds its own `--env-file` and `-f`.
3. In **Environment Variables**, set the LLM settings: `LLM_API_BASE` and `LLM_API_KEY` for a
   LiteLLM proxy, or a provider key such as `OPENAI_API_KEY`. Without one, the backend refuses to
   start. `localhost` means the server here, not your laptop. Set up email too (see
   [Email](#email)).
4. Check the domains. Coolify creates them from the `SERVICE_URL_*` variables:{% if cookiecutter.use_react_frontend == "y" %} `frontend` (the app){% else %} `api`{% endif %}
   and `minio` (port 9000, used for file downloads). A service with more than one port needs the
   port at the end of its domain, e.g. `http://minio-console.example.com:9001`. The port only tells the proxy
   where to send traffic; you open the URL without it.
5. Deploy. `prestart` runs the migrations and creates the bucket before the API starts.

The database password, MinIO login and `SECRET_KEY` are generated by Coolify on the first deploy
(`SERVICE_PASSWORD_*`, `SERVICE_USER_*`, `SERVICE_BASE64_*`) and kept after that. Don't change
them later: Postgres and MinIO only read their login when their volume is empty.

| Service | Domain | Notes |
|---|---|---|
{%- if cookiecutter.use_react_frontend == "y" %}
| `frontend` | generated (port 80) | The app; `/api` goes to FastAPI. |
{%- else %}
| `api` | generated (port 8000) | FastAPI. |
{%- endif %}
| `minio` | generated (port 9000) | Presigned upload and download URLs. A browser gets 403 or a redirect here: that's normal. |
| `minio` console | add `…:9001` | Log in with `SERVICE_USER_MINIO` / `SERVICE_PASSWORD_MINIO`. |
{%- if cookiecutter.use_flower == "y" %}
| `flower` | add `…:5555` | Login `admin` / `SERVICE_PASSWORD_FLOWER`. |
{%- endif %}

Anyone who has the URL of the MinIO console can reach its login page, so add that domain only
while you need it, or protect it (e.g. with Cloudflare Access).

Variables you may want to change: `REQUIRE_EMAIL_VERIFICATION`, `WEB_CONCURRENCY` (default 2), `WORKER_CONCURRENCY` (2) and
`INGEST_CONCURRENCY` (1), and the `LLM_*` and `RAG_*` settings (defaults come from the template
options).

#### Email

Coolify deployments send real email; Mailpit is only part of local development. The defaults are
for [Resend](https://resend.com), and any SMTP provider works.

1. Add your domain in Resend, create the DNS records it shows, and wait until it is verified.
2. Create an API key.
3. In **Environment Variables**, set `SMTP_PASSWORD` to the API key and `EMAILS_FROM` to an address
   on that domain, e.g. `noreply@{{ cookiecutter.domain_name }}`. Redeploy.

| Variable | Default |
|---|---|
| `SMTP_HOST` | `smtp.resend.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | `resend` |
| `SMTP_PASSWORD` | empty (required) |
| `SMTP_STARTTLS` | `true` |
| `SMTP_SSL` | `false` |
| `EMAILS_FROM` | `noreply@{{ cookiecutter.domain_name }}` |

Sign-up needs a confirmation email (`REQUIRE_EMAIL_VERIFICATION`), so until this is set up, new
accounts can't be confirmed.

#### Public access through a Cloudflare Tunnel

A tunnel publishes a server at home without opening ports on the router.

1. Create a tunnel in Cloudflare Zero Trust. In Coolify, add the **Cloudflared** service, set the
   token variable its compose file reads (`CLOUDFLARE_TUNNEL_TOKEN`), and deploy it.
2. Give the domains in Coolify `https://`, so that generated links, including file upload links,
   are `https` too. Redeploy.
3. For each host name, add a published application route in the tunnel to `https://localhost:443`
   with **No TLS Verify** on (the proxy's certificate doesn't match `localhost`).

Run one server per tunnel token: two servers sharing a token split the traffic between them.

Troubleshooting:

- **No email arrives:** check the worker's logs, then the provider's log of sent email. On an app
  first deployed with Mailpit, Coolify keeps the old `SMTP_*` values: update them in
  **Environment Variables** and redeploy.
- **Cloudflare returns 502:** check the tunnel route's service URL and **No TLS Verify**.
- **`prestart` exits with 137:** the server ran out of memory. Each Celery process holds about
  350 MB; give the server at least 4 GB (Coolify itself needs about 500 MB), or lower the
  concurrency variables.
- **`password authentication failed` in `prestart`:** the Postgres volume was created earlier with
  another login, e.g. by a deploy of `compose.yml`, whose volume has the same name. Postgres
  ignores `POSTGRES_PASSWORD` once its volume holds data. If it holds nothing you need, stop the
  app, delete the `<uuid>_postgres-data` volume on the server (and `<uuid>_minio-data` for MinIO)
  and redeploy.
- **The MinIO console domain is missing:** on an existing app, Coolify doesn't always create the
  domain for `SERVICE_URL_MINIOCONSOLE_9001`. Add it to the `minio` domains yourself, separated by
  a comma (`http://minio.example.com:9000,http://minio-console.example.com:9001`), then redeploy.
  Saving a domain alone doesn't change the running containers.
- **A domain returns 503:** the proxy has no route for that exact host name (check for a stray
  `www.`), or the app hasn't been redeployed since the domain changed.
- **`https://` fails on a `*.sslip.io` or private IP domain:** Let's Encrypt can't issue a
  certificate for an address it can't reach from the internet. Use `http://`, or a public domain.
