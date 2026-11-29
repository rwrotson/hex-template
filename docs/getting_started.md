# Getting Started

## Run locally

Install uv (it provides the Python version in `.python-version`), then:

```bash
cp .env.example .env
uv sync --all-extras --all-groups
uv run poe serve
```

`.env.example` sets `APP_AUTH__DISABLED=true`, so every request acts as the `local` principal with every scope. Without it, API routes return 401. Open <http://127.0.0.1:8000/docs> or try:

```bash
curl http://127.0.0.1:8000/live
curl http://127.0.0.1:8000/ready

ID=$(uuidgen)
curl -X POST http://127.0.0.1:8000/api/v1/todos -H 'Content-Type: application/json' \
  -d "{\"id\":\"$ID\",\"title\":\"Write docs\"}"
curl -X POST http://127.0.0.1:8000/api/v1/todos/$ID/complete -H 'Content-Type: application/json' \
  -d '{"expected_version":1}'
curl 'http://127.0.0.1:8000/api/v1/todos?status=done&limit=20'

JOB=$(uuidgen)
curl -X POST http://127.0.0.1:8000/api/v1/todo-summaries -H 'Content-Type: application/json' \
  -d "{\"id\":\"$JOB\"}"
curl http://127.0.0.1:8000/api/v1/todo-summaries/$JOB
```

The client chooses the todo ID, so repeating the create request returns the stored todo with 200 instead of creating a duplicate; the same ID with a different title returns 409. Completing requires the version the client last saw. Without `APP_POSTGRES__DSN` todos live in process memory and are lost on restart; see [Components](components.md).

## GraphQL and the CLI

```bash
uv sync --extra graphql --extra cli
APP_GRAPHQL__ENABLED=true uv run poe serve                      # POST /graphql; GraphiQL at GET /graphql in development
uv run hex-app todos create "From the CLI"                      # JSON on stdout; exit codes 1, 3 and 70 on failure
uv run hex-app todos list --status open
```

Without PostgreSQL each CLI call has its own in-memory todos, so use the PostgreSQL section below to see commands share data. See the README for the GraphQL fields and CLI commands.

## JWT and Keycloak

```bash
docker compose -f compose.yml -f compose.dev.yml --profile keycloak up -d --wait keycloak
export APP_AUTH__DISABLED=false   # or remove it from .env; it cannot be combined with the JWT settings
export APP_AUTH__ISSUER=http://localhost:8081/realms/app
export APP_AUTH__JWKS_URL=http://localhost:8081/realms/app/protocol/openid-connect/certs
export APP_AUTH__AUDIENCE=hex-app-api
uv sync --extra jwt && uv run poe serve
```

Request a token with the client `hex-app-local` (all scopes) or `hex-app-reader` (`todos:read` only) and send it as `Authorization: Bearer ...`; the README "Authentication" section has the `curl` commands. `/ready` reports `auth` while Keycloak is reachable.

## PostgreSQL

```bash
docker compose -f compose.yml -f compose.dev.yml --profile postgres up -d postgres
export APP_POSTGRES__DSN=postgresql+psycopg://app:app@localhost:5432/app   # or set it in .env
uv run poe migrate
uv run alembic check
uv run poe serve        # /ready now lists postgres
uv run poe test-live    # tests/integration against that database; truncates todos and outbox
```

`poe test-live` fails with a usage error when `APP_POSTGRES__DSN` is unset. Use a throwaway database for it, and stop the container with `docker compose -f compose.yml -f compose.dev.yml --profile postgres down`.

## Redis and jobs

```bash
docker compose -f compose.yml -f compose.dev.yml --profile redis up -d redis
export APP_REDIS__DSN=redis://localhost:6379/0 APP_JOBS__TRANSPORT=redis   # or set them in .env
uv run poe serve                                                           # /ready lists redis and jobs
uv run taskiq worker app.bootstrap.jobs:broker --workers 1                 # in a second terminal
```

Post `{"id": "<uuid>"}` to `/api/v1/todo-summaries` and poll `GET /api/v1/todo-summaries/<uuid>` until it is `succeeded`. The Redis part of `poe test-live` is skipped when `APP_REDIS__DSN` is unset; stop the container with `docker compose -f compose.yml -f compose.dev.yml --profile redis down`.

## Events and the todo history

```bash
docker compose -f compose.yml -f compose.dev.yml --profile postgres --profile kafka --profile mongodb up -d postgres kafka mongodb
export APP_POSTGRES__DSN=postgresql+psycopg://app:app@localhost:5432/app
export APP_EVENTS__TRANSPORT=kafka APP_MONGODB__DSN=mongodb://localhost:27017
uv run poe migrate
uv run poe serve                                                           # /ready lists postgres and mongodb
uv run python -m app.bootstrap.workers relay                               # second terminal
uv run python -m app.bootstrap.workers history --metrics-port 9101         # third terminal
```

Create and complete a todo, then `GET /api/v1/todos/<uuid>/history` returns both events, newest first. For RabbitMQ use the `rabbitmq` profile with `APP_EVENTS__TRANSPORT=rabbitmq` and `APP_EVENTS__RABBITMQ_URL=amqp://app:app@localhost:5672/`. The [operations runbook](operations.md) covers failed events and recovery.

## The whole stack in Docker

```bash
APP_ENV_FILE=deploy/dev/full.env docker compose -f compose.yml -f compose.dev.yml --profile full up --build --wait
```

Starts PostgreSQL, Redis, MongoDB, Kafka, Keycloak, the migrations, the API (JWT, GraphQL), the jobs worker, the relay and the history consumer. Request a token from Keycloak as in the JWT section, create and complete a todo, and read its history and a summary job. Tear it down with `docker compose -f compose.yml -f compose.dev.yml --profile full down -v`; see the [deployment guide](deployment.md).

## Quality checks

```bash
uv run poe check         # fmt-check, lint, lint-imports, typecheck, test
uv run poe quick         # lint, lint-imports, typecheck
uv run poe test-fast     # tests without coverage
uv run poe test-live     # integration tests (needs APP_POSTGRES__DSN; Redis, MongoDB, Kafka and RabbitMQ tests run when their variables are set)
uv run --all-extras --group docs properdocs build --strict
uv run pre-commit install
```

Tests run in parallel (pytest-xdist) and in random order (pytest-randomly prints the seed; reproduce a failure with `uv run poe test-fast -p randomly --randomly-seed=<seed>`). Sockets are blocked (pytest-socket).

## Add a feature

Start from the domain and work outward; the [adding a feature guide](adding_a_feature.md) lists every step, from `src/app/domain/<feature>/` to providers, migrations, `FEATURES` in `tests/test_architecture.py` and tests. See the [architecture guide](architecture.md) for the import rules and request flow.
