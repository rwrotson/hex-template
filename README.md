# hex-template

A GitHub template for a typed FastAPI service built with ports and adapters (hexagonal architecture) and [dishka](https://dishka.readthedocs.io/) dependency injection. The domain and application layers use only the standard library, every port has an in-memory adapter, and the service starts without credentials or external services. PostgreSQL storage with migrations (`postgres` extra) and a Redis cache with Taskiq background jobs (`redis` extra, `rabbitmq` for the RabbitMQ job transport) are opt-in components, as are todo events through a transactional outbox to Kafka (`kafka` extra) or RabbitMQ (`rabbitmq` extra) with a relay and idempotent consumers, and a MongoDB history projection (`mongodb` extra). JWT bearer authentication (`jwt` extra) is verified against a JWKS, with a development Keycloak profile. A GraphQL endpoint (`graphql` extra) and an operator CLI (`cli` extra) drive the same use cases as REST. Each component is listed, with its extra, settings and the files to delete to remove it, in [components](docs/components.md).

## What Is Included

- Domain, application, adapters and bootstrap layers; FastAPI app factory with a dishka container per lifespan, Pydantic Settings, JSON logs with request and trace IDs, Prometheus metrics, optional OpenTelemetry traces
- A `todos` example feature: idempotent creation by client UUID, optimistic concurrency with `expected_version`, pagination, a summary job, fail-closed authentication with scopes
- `/live` and dependency-aware `/ready`, RFC 9457 problem details with a machine-readable `code`, OpenAPI at `/docs` outside production
- Strict MyPy, Ruff, import-linter layer contracts, an architecture test that keeps platform code independent of features, pytest with a 95% coverage gate, parallel (xdist) random-order runs, and sockets blocked outside live tests, a lowest-dependency test job, uv, poethepoet, pre-commit, Commitizen
- Optional PostgreSQL unit of work (SQLAlchemy async, psycopg 3) with idempotent inserts, versioned updates, outbox and quarantine tables, Alembic migrations and a migrated-schema readiness check
- Optional events: outbox rows staged in the todo transaction, a leased relay with retries and backoff, at-least-once consumers that retry, quarantine and release, a `retry-event` command, and a MongoDB todo history at `/api/v1/todos/{id}/history`
- Optional GraphQL endpoint and operator CLI over the same use cases, JWT/JWKS authentication with a development Keycloak profile
- Multi-stage Docker image with cached dependency layers (one image for the API, workers, migrations and CLI), hot reload Compose with a `full` profile that runs the whole stack, hardened VPS Compose with log rotation
- Release images for amd64 and arm64 on GHCR, ProperDocs reference on GitHub Pages

## Stack

- **[FastAPI](https://fastapi.tiangolo.com/)** + **[Uvicorn](https://www.uvicorn.org/)** — async web framework and server
- **[dishka](https://dishka.readthedocs.io/)** — dependency injection container
- **[SQLAlchemy](https://www.sqlalchemy.org/)** + **[Alembic](https://alembic.sqlalchemy.org/)** + **[psycopg](https://www.psycopg.org/psycopg3/)** — PostgreSQL storage, outbox and migrations (extra `postgres`)
- **[FastStream](https://faststream.ag2.ai/)** — Kafka and RabbitMQ transports for events (extras `kafka`, `rabbitmq`)
- **[Taskiq](https://taskiq-python.github.io/)** + **[redis-py](https://redis.readthedocs.io/)** — background jobs and cache (extra `redis`)
- **[PyMongo](https://pymongo.readthedocs.io/)** — todo history projection (extra `mongodb`)
- **[PyJWT](https://pyjwt.readthedocs.io/)** — RS256 bearer tokens against a JWKS (extra `jwt`)
- **[Strawberry](https://strawberry.rocks/)** — GraphQL endpoint (extra `graphql`)
- **[Typer](https://typer.tiangolo.com/)** — operator CLI `hex-app` (extra `cli`)
- **[Pydantic Settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)** — environment-based configuration
- **[structlog](https://www.structlog.org/)** — structured JSON logs; console output in development
- **[Prometheus client](https://prometheus.github.io/client_python/)** + **[OpenTelemetry](https://opentelemetry.io/)** — metrics and optional traces
- **[uv](https://docs.astral.sh/uv/)** — package management and build backend
- **[Ruff](https://docs.astral.sh/ruff/)** — linting and formatting
- **[MyPy](https://mypy.readthedocs.io/)** — strict type checking
- **[pytest](https://docs.pytest.org/)** + **[pytest-xdist](https://github.com/pytest-dev/pytest-xdist)** + **[pytest-randomly](https://github.com/pytest-dev/pytest-randomly)** — parallel tests in random order with coverage enforcement
- **[import-linter](https://import-linter.readthedocs.io/)** + **[grimp](https://grimp.readthedocs.io/)** — layer boundary contracts and the architecture test
- **[poethepoet](https://poethepoet.natn.io/)** — task runner
- **[commitizen](https://commitizen-tools.github.io/commitizen/)** — Conventional Commits + automated versioning and CHANGELOG
- **[ProperDocs](https://properdocs.org/)** + **[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/)** — documentation site

## Requirements

- Python 3.14+ (uv installs the version from `.python-version`)
- [uv](https://docs.astral.sh/uv/)
- Docker with Compose, optional, for containers and the development PostgreSQL

## Getting Started

```bash
cp .env.example .env
uv sync --all-extras --all-groups
uv run poe serve
```

## Usage

`.env.example` sets `APP_AUTH__DISABLED=true` for development, so every request acts as a local principal with every scope; without it, API routes fail closed with 401.

```bash
curl http://127.0.0.1:8000/live
curl http://127.0.0.1:8000/ready

ID=$(uuidgen)
curl -X POST http://127.0.0.1:8000/api/v1/todos -H 'Content-Type: application/json' \
  -d "{\"id\":\"$ID\",\"title\":\"Write docs\"}"
curl -X POST http://127.0.0.1:8000/api/v1/todos/$ID/complete -H 'Content-Type: application/json' \
  -d '{"expected_version":1}'
curl http://127.0.0.1:8000/api/v1/todos
```

| Route | Scope | Purpose |
| --- | --- | --- |
| `POST /api/v1/todos` | `todos:write` | Create a todo with a client-chosen UUID; a retry returns 200 with the stored todo |
| `GET /api/v1/todos` | `todos:read` | List todos (`status`, `offset`, `limit`) with `has_more` |
| `GET /api/v1/todos/{todo_id}` | `todos:read` | Read one todo |
| `POST /api/v1/todos/{todo_id}/complete` | `todos:write` | Complete a todo at `expected_version` |
| `POST /api/v1/todo-summaries` | `jobs:manage` | Start a job that counts todos by status |
| `GET /api/v1/todo-summaries/{job_id}` | `jobs:manage` | Read the caller's summary job |
| `GET /api/v1/todos/{todo_id}/history` | `todos:read` | Read the todo's recorded events (only with MongoDB and events) |

### Authentication

| Mode | Settings | Result |
| --- | --- | --- |
| Fail closed (default) | nothing set | Every API route returns 401 with `WWW-Authenticate: Bearer` |
| Development | `APP_AUTH__DISABLED=true` | Every request acts as the `local` principal with every scope; rejected in production and together with the JWT settings |
| JWT bearer tokens | `APP_AUTH__ISSUER`, `APP_AUTH__JWKS_URL`, `APP_AUTH__AUDIENCE` (extra `jwt`) | The token must be signed with RS256 by a key of the JWKS and carry `iss`, `aud`, `sub` and `exp`; its space-separated `scope` claim grants the scopes in the table above |

An invalid or expired token returns 401, a valid token without the route's scope 403, and an unreachable JWKS 503 (`UNAVAILABLE`); `/ready` reports the JWKS as `auth` (the process keeps serving tokens signed by cached keys for `APP_AUTH__JWKS_MAX_AGE` seconds, 300 by default). `jwks_url` may use another host than `issuer`, for example a service name inside a Compose network. The `jwt` extra (`uv sync --extra jwt`) is needed in the image when the settings are present.

The `keycloak` Compose profile starts a development identity provider with the realm from `deploy/keycloak/realm.json` (client `hex-app-local` with all three scopes, `hex-app-reader` with `todos:read` only, audience `hex-app-api`). Remove `APP_AUTH__DISABLED` and set the three `APP_AUTH__` values from `.env.example`, then:

```bash
TOKEN=$(curl -fsS http://localhost:8081/realms/app/protocol/openid-connect/token \
  -d grant_type=client_credentials -d client_id=hex-app-local \
  -d client_secret=local-development-only | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
ID=$(uuidgen)
curl -X POST http://127.0.0.1:8000/api/v1/todos -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d "{\"id\":\"$ID\",\"title\":\"Write docs\"}"
curl http://127.0.0.1:8000/api/v1/todos -H "Authorization: Bearer $TOKEN"
```

The OpenAPI schema is served at `/docs` outside production. See [architecture](docs/architecture.md) for the request flow and [components](docs/components.md) for the in-memory defaults and PostgreSQL.

## GraphQL

Install the `graphql` extra (Strawberry) and set `APP_GRAPHQL__ENABLED=true`; the endpoint is `POST /graphql` and is absent (404) otherwise. It calls the same use cases as REST, with the same scopes (`todos:read` for queries, `todos:write` for mutations), bearer tokens and error codes (`UNAUTHENTICATED`, `FORBIDDEN`, `NOT_FOUND`, `CONFLICT`, `INVALID_INPUT`, `INVALID_STATE`, `UNAVAILABLE`, `INTERNAL` in `errors[].extensions.code`; unexpected failures get a generic message). Queries over `GET`, batches and subscriptions are off, nesting is limited by `APP_GRAPHQL__MAX_DEPTH` (10), and GraphiQL is served at `GET /graphql` only while docs are enabled.

```bash
uv sync --extra graphql
APP_GRAPHQL__ENABLED=true uv run poe serve
ID=$(uuidgen)
curl -s http://127.0.0.1:8000/graphql -H 'Content-Type: application/json' \
  -d '{"query": "mutation { createTodo(id: \"'"$ID"'\", title: \"Write docs\") { id status version } }"}'
curl -s http://127.0.0.1:8000/graphql -H 'Content-Type: application/json' \
  -d '{"query": "{ todos(status: OPEN, limit: 10) { items { id title version } hasMore } }"}'
```

Fields: `todo(id)`, `todos(status, offset, limit)`, `createTodo(id, title, description)` (idempotent by ID), `completeTodo(id, expectedVersion)` and, only with MongoDB and events, `todoHistory(id, offset, limit)`.

## Operator CLI

Install the `cli` extra (Typer); `uv run hex-app` is the console script (`python -m app.bootstrap.cli` also works). It is a trusted operator tool: each command builds its own container from the same `APP_*` settings (without the HTTP-only JWT verifier) and calls the use cases directly, with no token and no scope check, so run it only where you could run a database client. Results are JSON on stdout; logs go to stderr.

```bash
uv sync --extra cli
uv run hex-app todos create "Write docs" [--description TEXT] [--id UUID]   # repeat --id to retry idempotently
uv run hex-app todos get UUID
uv run hex-app todos list [--status open|done] [--offset N] [--limit N]
uv run hex-app todos complete UUID --expected-version 1
uv run hex-app todos history UUID            # only with MongoDB and events
```

Exit codes: 0 success, 1 request rejected (invalid input or state, not found, conflict; printed as `CODE: message` on stderr), 2 invalid usage, 3 dependency unavailable (including refused connections), 70 internal error. Without `APP_POSTGRES__DSN` todos live in the memory of one process, so commands do not see each other's data; configure PostgreSQL to use the CLI across invocations. Long-running workers stay at `python -m app.bootstrap.workers` (relay, consumers, `retry-event`) and `taskiq worker`: they need signal handling, a metrics port and a readiness file, which a one-shot command does not.

## Architecture

Inbound adapters (HTTP with REST and GraphQL, the CLI, event consumers) call use cases in `app.application`, which apply rules from `app.domain` and depend only on ports. Outbound adapters implement the ports; `app.bootstrap` wires them with dishka. Import-linter contracts and `tests/test_architecture.py` enforce these boundaries; see [architecture](docs/architecture.md).

## Development

Run development tasks with [poethepoet](https://poethepoet.natn.io/):

```bash
uv run poe check        # format check, lint, import contracts, type check, tests
uv run poe quick        # lint, import contracts, type check
uv run poe fmt          # rewrite formatting
uv run poe docs         # serve the docs locally (ProperDocs)
uv run pre-commit install
```

Claude Code hooks in `.claude/` format and autofix the Python file just edited and run `poe quick` at the end of a turn when Python files changed. Personal overrides go in `.claude/settings.local.json`, which is git-ignored.

## PostgreSQL

Todos live in process memory until PostgreSQL is configured:

```bash
docker compose -f compose.yml -f compose.dev.yml --profile postgres up -d postgres
export APP_POSTGRES__DSN=postgresql+psycopg://app:app@localhost:5432/app
uv run poe migrate        # alembic upgrade head
uv run alembic check      # migrations match the models
uv run poe test-live      # tests/integration; needs the DSN, truncates todos and outbox
```

`/ready` lists `postgres` and returns 503 until the database is migrated and reachable; `/live` and startup never depend on it. `APP_ENVIRONMENT=production` requires the DSN.

## Redis and background jobs

Without Redis nothing is cached and the summary job runs inline. With the `redis` extra:

```bash
docker compose -f compose.yml -f compose.dev.yml --profile redis up -d redis
export APP_REDIS__DSN=redis://localhost:6379/0                 # todo cache, job state, `redis` in /ready
export APP_JOBS__TRANSPORT=redis                               # any APP_JOBS__* variable enables Taskiq jobs
uv run taskiq worker app.bootstrap.jobs:broker --workers 1     # separate process; metrics on :9100
```

`POST /api/v1/todo-summaries` then enqueues the job and `GET /api/v1/todo-summaries/{id}` reports `queued`, `running`, `succeeded` or `failed`. Keep one worker process, because the Prometheus client is not multiprocess. `/ready` lists `redis` and `jobs`; a Redis outage turns `/ready` into 503, cache reads degrade to misses, and `/live` stays up. Jobs require `APP_REDIS__DSN`; set `APP_JOBS__TRANSPORT=rabbitmq` and `APP_JOBS__RABBITMQ_URL` (extra `rabbitmq`) to carry the tasks over RabbitMQ. The live Redis tests run with `poe test-live` when `APP_REDIS__DSN` is set (they are skipped otherwise).

## Events and the todo history

With `APP_EVENTS__*` set (requires PostgreSQL) every todo change also stages an event in the `outbox` table of the same transaction; the API never talks to the broker. The relay publishes the outbox to Kafka (extra `kafka`) or RabbitMQ (extra `rabbitmq`), and the `history` consumer projects the events into MongoDB (extra `mongodb`), which enables `GET /api/v1/todos/{id}/history`:

```bash
docker compose -f compose.yml -f compose.dev.yml --profile postgres --profile kafka --profile mongodb up -d postgres kafka mongodb
export APP_POSTGRES__DSN=postgresql+psycopg://app:app@localhost:5432/app
export APP_EVENTS__TRANSPORT=kafka APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS=localhost:9092
export APP_MONGODB__DSN=mongodb://localhost:27017
uv run poe migrate
uv run python -m app.bootstrap.workers relay                              # metrics on :9100
uv run python -m app.bootstrap.workers history --metrics-port 9101        # second worker on the same host
uv run python -m app.bootstrap.workers retry-event EVENT_UUID             # retry a failed outbox event
```

Delivery is at least once and consumers are idempotent; messages that cannot be applied are kept in `event_quarantine`. `/ready` of the API lists `mongodb` but not the broker; each worker keeps `/tmp/app-worker-ready` while its own dependencies (PostgreSQL, the broker, MongoDB for `history`) answer. Use `APP_EVENTS__TRANSPORT=rabbitmq` with `APP_EVENTS__RABBITMQ_URL` and the `rabbitmq` profile for RabbitMQ. The live tests cover each transport when `APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS`, `APP_EVENTS__RABBITMQ_URL` and `APP_MONGODB__DSN` are set. See the [operations runbook](docs/operations.md) for recovery and transport switches.

## Docs

```bash
uv run --all-extras --group docs properdocs serve
uv run --all-extras --group docs properdocs build --strict
```

Source is in `docs/`. ProperDocs generates the API reference from public docstrings and the configuration page from `Settings`. The release workflow deploys the site to GitHub Pages.

## Versioning & Changelog

This template uses [Conventional Commits](https://www.conventionalcommits.org/) enforced by a `commit-msg` pre-commit hook.

```bash
uv run cz bump
git push origin main --tags

uv run cz changelog --dry-run
```

Bump type is inferred automatically: `fix:` → patch, `feat:` → minor, `feat!:` / `BREAKING CHANGE` → major (minor while the version is `0.x`). `cz bump` creates the tag locally; pushing it starts the release workflow.

## Configuration

`app.config.Settings` defines defaults in code and reads `APP_*` environment variables and `.env`. Nested sections use `__`, for example `APP_AUTH__DISABLED`. `APP_AUTH__DISABLED=true` is for development only; `Settings` rejects it when `APP_ENVIRONMENT=production`. Bearer JWT verification is enabled by `APP_AUTH__ISSUER`, `JWKS_URL` and `AUDIENCE` together (`JWKS_TIMEOUT`, `JWKS_MAX_AGE` and `JWKS_UNKNOWN_KEY_INTERVAL` tune the key cache). PostgreSQL is enabled by `APP_POSTGRES__DSN` and tuned with `APP_POSTGRES__POOL_SIZE`, `MAX_OVERFLOW`, `POOL_TIMEOUT` and `CONNECT_TIMEOUT`; production requires it. Redis is enabled by `APP_REDIS__DSN` (pool, timeouts and `CACHE_TTL` under `APP_REDIS__`); background jobs by any `APP_JOBS__` variable (`TRANSPORT`, `RABBITMQ_URL`, `TTL`, `QUEUE_NAME`) and require Redis. Events are enabled by any `APP_EVENTS__` variable (`TRANSPORT`, `KAFKA_BOOTSTRAP_SERVERS`, `RABBITMQ_URL`, `DESTINATION`, `CONSUMER_GROUP_PREFIX`, `PUBLISH_ATTEMPTS`, `DELIVERY_ATTEMPTS`) and require PostgreSQL; the todo history by `APP_MONGODB__DSN` (`DATABASE`, `MAX_POOL_SIZE`, `SERVER_SELECTION_TIMEOUT`), which requires events. Secrets are `SecretStr` values; see [Credentials](#credentials). CORS defaults to no browser origins and trusted hosts default to localhost; add your external hostname to `APP_ALLOWED_HOSTS`. OpenAPI docs are disabled when `APP_ENVIRONMENT=production` unless `APP_DOCS_ENABLED=true`. See [.env.example](.env.example) and the generated configuration page in the documentation site.

## Credentials

The default components need no credentials. Secret settings are `SecretStr` values, masked in logs and reprs; each one added with an optional component is listed here with instructions. Set them in the untracked `.env` or in your deployment secret store, never in the repository.

### Keycloak development client secret

The realm in `deploy/keycloak/realm.json` defines the clients `hex-app-local` and `hex-app-reader` with the secret `local-development-only`. It is committed on purpose, works only against the `keycloak` Compose profile on localhost and must never be used anywhere else. JWT verification itself needs no secret, only the public issuer, JWKS URL and audience. To use a real identity provider:

1. In your IdP (Keycloak, Auth0, Entra ID, Okta, ...) register this API as a resource with an identifier and use it as `APP_AUTH__AUDIENCE`; make the IdP put it in the `aud` claim of access tokens (in Keycloak with an audience mapper).
2. Define the scopes `todos:read`, `todos:write` and `jobs:manage` and make the IdP emit them as the space-separated `scope` claim (some providers call it `scp` or put it in a list; adapt `JWTVerifier` if so). Tokens must be signed with RS256 and have a `kid`.
3. Create one confidential client per calling service (client-credentials grant), generate its secret in the IdP, keep it in that service's secret store and grant it only the scopes it needs. Rotate the secret there; this API never sees it.
4. Set `APP_AUTH__ISSUER` to the `iss` value exactly as tokens carry it, `APP_AUTH__JWKS_URL` to the IdP's JWKS endpoint (`jwks_uri` in its OpenID discovery document) and install the `jwt` extra (`UV_SYNC_EXTRAS=--extra jwt` for the release image).
5. Check `/ready`: it reports `auth` as `ok`; then request a token and call the API.

### `APP_POSTGRES__DSN`

The SQLAlchemy URL of the application database, `postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE` (the psycopg driver prefix is required). It contains the database password.

1. Create a database and a role that owns it (for example `CREATE ROLE app LOGIN PASSWORD '...'; CREATE DATABASE app OWNER app;`). Generate the password with `openssl rand -base64 24`; URL-encode characters such as `@`, `:` or `/` in it. Managed services show the same values in their connection settings.
2. Put the URL in the untracked `.env` or your secret store as `APP_POSTGRES__DSN=...`. Use a role that may create tables, because the same DSN runs the Alembic migrations.
3. Install the extra (`uv sync --extra postgres`, or `UV_SYNC_EXTRAS=--extra postgres` for the release image) and run `uv run poe migrate`.
4. Check `/ready`: it reports `postgres` as `ok` once the database is reachable and migrated. For local development the `postgres` Compose profile uses `postgresql+psycopg://app:app@localhost:5432/app`; never reuse that password elsewhere.

### `APP_REDIS__DSN`

The URL of the Redis server, `redis://[:PASSWORD@]HOST:6379/DB` (`rediss://` for TLS). It may contain the password.

1. Provision Redis (managed service or `redis-server --requirepass ...`) and generate the password with `openssl rand -base64 24`; URL-encode special characters in it.
2. Put the URL in the untracked `.env` or your secret store as `APP_REDIS__DSN=...`; jobs and the worker use the same value.
3. Install the extra (`uv sync --extra redis`, or `UV_SYNC_EXTRAS=--extra redis` for the release image).
4. Check `/ready`: it reports `redis` as `ok`. For local development the `redis` Compose profile uses `redis://localhost:6379/0` without a password; never expose it beyond localhost.

### `APP_JOBS__RABBITMQ_URL`

The AMQP URL, `amqp://USER:PASSWORD@HOST:5672/VHOST`, needed only when `APP_JOBS__TRANSPORT=rabbitmq`.

1. Create a RabbitMQ user and virtual host for the application (`rabbitmqctl add_user app '...'`, `rabbitmqctl add_vhost app`, `rabbitmqctl set_permissions -p app app ".*" ".*" ".*"`); generate the password with `openssl rand -base64 24` and URL-encode special characters.
2. Put the URL in the untracked `.env` or your secret store as `APP_JOBS__RABBITMQ_URL=...`, for both the API and the worker.
3. Install the extras (`uv sync --extra redis --extra rabbitmq`); job state still lives in Redis.
4. Start the worker and check that `/ready` reports `jobs` as `ok`.

### `APP_EVENTS__RABBITMQ_URL`

The AMQP URL of the event broker, `amqp://USER:PASSWORD@HOST:5672/VHOST`, needed only when `APP_EVENTS__TRANSPORT=rabbitmq`. It is separate from `APP_JOBS__RABBITMQ_URL`, so events and jobs may use different brokers or users.

1. Create a RabbitMQ user and virtual host for events (`rabbitmqctl add_user app-events '...'`, `rabbitmqctl add_vhost events`, `rabbitmqctl set_permissions -p events app-events ".*" ".*" ".*"`); generate the password with `openssl rand -base64 24` and URL-encode special characters.
2. Put the URL in the untracked `.env` or your secret store as `APP_EVENTS__RABBITMQ_URL=...` for the relay and the consumers (the API does not connect to the broker).
3. Install the extras (`uv sync --extra postgres --extra rabbitmq`).
4. Start the relay and check its healthcheck (`/tmp/app-worker-ready` exists) and `app_dependency_available{dependency="events"} 1` on its metrics port. The `rabbitmq` Compose profile uses `amqp://app:app@localhost:5672/`; never reuse that password elsewhere.

### `APP_MONGODB__DSN`

The MongoDB connection string of the todo history, `mongodb://USER:PASSWORD@HOST:27017/?authSource=admin` (or `mongodb+srv://...`). It may contain the password.

1. Create a user with `readWrite` on the history database (`db.createUser({user: "app", pwd: "...", roles: [{role: "readWrite", db: "app"}]})`); generate the password with `openssl rand -base64 24` and URL-encode special characters.
2. Put the string in the untracked `.env` or your secret store as `APP_MONGODB__DSN=...` for the API and the `history` consumer; `APP_MONGODB__DATABASE` names the database (default `app`).
3. Install the extra (`uv sync --extra mongodb`); events must be configured too.
4. Check `/ready`: it reports `mongodb` as `ok`. The `mongodb` Compose profile uses `mongodb://localhost:27017` without a password; never expose it beyond localhost.

## Project Structure

```text
src/app/domain/                 entities, rules, domain events and domain errors
src/app/application/            use cases, ports (Protocol interfaces) and application errors
src/app/adapters/inbound/http/  routers, GraphQL schema and context, wire schemas, problem details, middleware, auth, pagination
src/app/adapters/inbound/cli/   Typer commands, exit codes and JSON output of the operator CLI
src/app/adapters/inbound/events/ event consumer loop (retry, quarantine, ack/release) and the todo history handler
src/app/adapters/messaging/     Transport port with Kafka and RabbitMQ (FastStream) transports
src/app/adapters/wire/          published event contracts (TodoEventData, schema_version 1)
src/app/adapters/outbound/      port implementations (memory/: todo unit of work, null cache, inline jobs; sql/: PostgreSQL; redis/: cache and job state; mongo/: todo history; taskiq.py: broker and job submission)
src/app/bootstrap/              dishka providers, readiness checks, FastAPI factory, `hex-app` CLI, Taskiq and event workers
src/app/config/                 Pydantic Settings with environment overrides and code defaults
src/app/core/                   logs, metrics, tracing
compose.yml                     production VPS service
compose.dev.yml                 development override with hot reload, per-backend profiles (postgres, redis, mongodb, kafka, rabbitmq, keycloak) and the `full` profile; worker services `jobs`, `relay` (profile `events`) and `history` in both files
deploy/                         keycloak/realm.json (development realm) and dev/full.env (settings of the `full` stack)
docs/                           site sources, agent guides under docs/agents/
migrations/, alembic.ini        Alembic environment and revisions (0001_platform, 0002_todos)
```

## CI/CD

`.github/workflows/ci.yml` runs on every push and pull request. The `test` job runs on Ubuntu only because the service targets Linux. Jobs cover formatting, lint, import-linter contracts, strict MyPy, tests with a 95% coverage gate, tests against the lowest allowed direct dependencies, a PostgreSQL, Redis, MongoDB, Kafka and RabbitMQ integration job (Keycloak is not in CI; `tests/integration/test_keycloak.py` runs when `APP_AUTH__*` points at the dev profile) (migrations, `alembic check`, live tests), package, docs, and container builds with a container smoke test, a dependency audit, and an image vulnerability scan (CRITICAL/HIGH with an available fix).

`.github/workflows/release.yml` runs on version tags (`v*`) or via `workflow_dispatch`. It runs CI first and checks that the tag matches the project version. Tags then publish an amd64/arm64 image to GHCR and the ProperDocs site to GitHub Pages; manual runs only build and scan the image. Set Pages Source to **GitHub Actions** and allow `v*` tags in the `github-pages` environment.

## Docker and Deployment

For hot reload:

```bash
cp .env.example .env
docker compose -f compose.yml -f compose.dev.yml up --build
```

To run everything at once (PostgreSQL, Redis, MongoDB, Kafka, Keycloak, migrations, the API with JWT and GraphQL, the jobs worker, the relay and the history consumer):

```bash
APP_ENV_FILE=deploy/dev/full.env docker compose -f compose.yml -f compose.dev.yml --profile full up --build --wait
docker compose -f compose.yml -f compose.dev.yml --profile full down -v     # stop and delete the volumes
```

`deploy/dev/full.env` holds the settings with Compose service names as hosts and the same development credentials as `.env.example`; request a token as shown in [Authentication](#authentication). Single profiles work on their own, as follows. With the `postgres` and `redis` profiles Compose also starts a development PostgreSQL and Redis; the `jobs` profile starts the Taskiq worker (needs `APP_REDIS__DSN` and `APP_JOBS__*` in `.env` and the `redis` extra in the image). The `keycloak` profile starts a development identity provider on `localhost:8081` (realm `app`; set the `APP_AUTH__` JWT values, see [Authentication](#authentication); inside the Compose network the JWKS URL is `http://keycloak:8080/realms/app/protocol/openid-connect/certs` while the issuer stays `http://localhost:8081/realms/app`). The `mongodb`, `kafka` and `rabbitmq` profiles start the event backends, and the `events` and `history` profiles the relay and the history consumer (need `APP_EVENTS__*`, `APP_MONGODB__DSN` for `history`, and the `postgres`, `kafka` or `rabbitmq` and `mongodb` extras in the image; inside the Compose network use `kafka:19092`, `rabbitmq` and `mongodb` as hosts). The same image runs every process: `python -m app.bootstrap.workers relay|history`, `taskiq worker app.bootstrap.jobs:broker --workers 1`, `alembic upgrade head` and `hex-app` (extra `cli`) differ only in the command, and `UV_SYNC_EXTRAS=--all-extras` builds it with every driver. For a VPS, set `IMAGE_REF=ghcr.io/OWNER/REPO:0.1.0` and the production settings in `.env`, then run `docker compose pull && docker compose up -d`. Remove `APP_AUTH__DISABLED` from the production `.env`. Set the repository variable `UV_SYNC_EXTRAS` (for example `--extra postgres --extra redis`; `postgres` is required in production) before tagging, and run `docker compose --profile migrate run --rm migrate` to apply migrations. The service binds to `127.0.0.1:8000` on the host. Put your reverse proxy in front of that address and **block `/metrics`** from public access. See the [deployment guide](docs/deployment.md).

## Using This Template

1. Select **Use this template** on GitHub and clone your new repository.
2. Change the distribution name in `pyproject.toml` and `DISTRIBUTION` in `src/app/bootstrap/http.py`, the project title in README and `properdocs.yml`, `APP_NAME`, and the GitHub URLs. Rename the `app` package only if your project needs a unique import name, and then update `module-name`, imports, import-linter, coverage, MyPy, and documentation generation together.
3. Add your own features (domain, application, adapters, providers; see [adding a feature](docs/adding_a_feature.md)), choose component extras (or remove components you do not need, see the [enable or remove table](docs/components.md#enable-or-remove-a-component)), and configure secrets in `.env` or your deployment secret store. Keep `.env` untracked.
4. Configure GitHub Pages to use GitHub Actions. A `v*` tag runs CI (including a container smoke test), checks the tag against the project version, then publishes the docs and a GHCR image; manual release runs only build and scan the image. The VPS pull and Compose restart are manual.

See the [renaming checklist](docs/notes.md#renaming-the-template) for every file that carries the project name.

### Remove the Example Feature

The `todos` feature is meant to be copied, then deleted. When your first real feature exists, remove:

- `src/app/domain/todos/`, `src/app/application/todos/`, `src/app/adapters/inbound/http/todos/`, and `src/app/adapters/outbound/memory/todos.py`
- `src/app/adapters/outbound/sql/todos.py`, `migrations/versions/0002_todos.py` (add a revision that drops the table), `src/app/bootstrap/postgres.py` todo parts, and the todo parts of `tests/integration/`
- `src/app/adapters/inbound/http/todos/graphql.py`, `src/app/adapters/inbound/cli/todos.py` and the todo parts of `src/app/bootstrap/http.py` (`graphql_router`)
- `src/app/adapters/wire/todos.py`, `src/app/adapters/inbound/events/todos.py`, `src/app/adapters/outbound/mongo/todos_history.py`, `src/app/adapters/inbound/http/todos/history.py`, `src/app/bootstrap/mongodb.py` todo parts and the `history` entry of `CONSUMERS` in `src/app/bootstrap/workers.py`
- the summary job parts of `src/app/bootstrap/taskiq.py`, `src/app/bootstrap/jobs.py` and the todo cache in `src/app/bootstrap/redis.py`
- `MemoryTodosProvider` and `TodosProvider` in `src/app/bootstrap/ioc.py` and the todo `include_router` lines in `src/app/bootstrap/http.py`
- the todo layer contracts in `pyproject.toml` and `todos` in `FEATURES` in `tests/test_architecture.py`
- `tests/domain/test_todos.py`, `tests/application/test_todos.py`, `tests/adapters/inbound/http/test_todos.py`, `tests/adapters/outbound/memory/test_todos.py`, `tests/contracts/todo_unit_of_work.py`, and the todo routes in the other HTTP tests
- the todo sections in `docs/architecture.md`, `docs/components.md`, `docs/getting_started.md`, `docs/agents/features/todos.md`, and this README

Then run `uv run poe check`.

## Author

Igor Lashkov — rwrotson@yandex.ru
