# hex-template

A GitHub template for a typed FastAPI service built with ports and adapters (hexagonal architecture) and [dishka](https://dishka.readthedocs.io/) dependency injection. The domain and application layers use only the standard library, every port has an in-memory adapter, and the service starts without credentials or external services. PostgreSQL storage with migrations is an opt-in component (`postgres` extra).

## What Is Included

- Domain, application, adapters and bootstrap layers; FastAPI app factory with a dishka container per lifespan, Pydantic Settings, JSON logs with request and trace IDs, Prometheus metrics, optional OpenTelemetry traces
- A `todos` example feature: idempotent creation by client UUID, optimistic concurrency with `expected_version`, pagination, a summary job, fail-closed authentication with scopes
- `/live` and dependency-aware `/ready`, RFC 9457 problem details with a machine-readable `code`, OpenAPI at `/docs` outside production
- Strict MyPy, Ruff, import-linter layer contracts, an architecture test that keeps platform code independent of features, pytest with a 95% coverage gate, parallel (xdist) random-order runs, and sockets blocked outside live tests, a lowest-dependency test job, uv, poethepoet, pre-commit, Commitizen
- Optional PostgreSQL unit of work (SQLAlchemy async, psycopg 3) with idempotent inserts, versioned updates, outbox and quarantine tables, Alembic migrations and a migrated-schema readiness check
- Multi-stage Docker image with cached dependency layers, hot reload Compose, VPS Compose with log rotation
- Release images for amd64 and arm64 on GHCR, ProperDocs reference on GitHub Pages

## Stack

- **[FastAPI](https://fastapi.tiangolo.com/)** + **[Uvicorn](https://www.uvicorn.org/)** — async web framework and server
- **[dishka](https://dishka.readthedocs.io/)** — dependency injection container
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

The OpenAPI schema is served at `/docs` outside production. See [architecture](docs/architecture.md) for the request flow and [components](docs/components.md) for the in-memory defaults and PostgreSQL.

## Architecture

Inbound adapters (HTTP) call use cases in `app.application`, which apply rules from `app.domain` and depend only on ports. Outbound adapters implement the ports; `app.bootstrap` wires them with dishka. Import-linter contracts and `tests/test_architecture.py` enforce these boundaries; see [architecture](docs/architecture.md).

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

`app.config.Settings` defines defaults in code and reads `APP_*` environment variables and `.env`. Nested sections use `__`, for example `APP_AUTH__DISABLED`. `APP_AUTH__DISABLED=true` is for development only; `Settings` rejects it when `APP_ENVIRONMENT=production`. PostgreSQL is enabled by `APP_POSTGRES__DSN` and tuned with `APP_POSTGRES__POOL_SIZE`, `MAX_OVERFLOW`, `POOL_TIMEOUT` and `CONNECT_TIMEOUT`; production requires it. Secrets are `SecretStr` values; see [Credentials](#credentials). CORS defaults to no browser origins and trusted hosts default to localhost; add your external hostname to `APP_ALLOWED_HOSTS`. OpenAPI docs are disabled when `APP_ENVIRONMENT=production` unless `APP_DOCS_ENABLED=true`. See [.env.example](.env.example) and the generated configuration page in the documentation site.

## Credentials

The default components need no credentials. Secret settings are `SecretStr` values, masked in logs and reprs; each one added with an optional component is listed here with instructions. Set them in the untracked `.env` or in your deployment secret store, never in the repository.

### `APP_POSTGRES__DSN`

The SQLAlchemy URL of the application database, `postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE` (the psycopg driver prefix is required). It contains the database password.

1. Create a database and a role that owns it (for example `CREATE ROLE app LOGIN PASSWORD '...'; CREATE DATABASE app OWNER app;`). Generate the password with `openssl rand -base64 24`; URL-encode characters such as `@`, `:` or `/` in it. Managed services show the same values in their connection settings.
2. Put the URL in the untracked `.env` or your secret store as `APP_POSTGRES__DSN=...`. Use a role that may create tables, because the same DSN runs the Alembic migrations.
3. Install the extra (`uv sync --extra postgres`, or `UV_SYNC_EXTRAS=--extra postgres` for the release image) and run `uv run poe migrate`.
4. Check `/ready`: it reports `postgres` as `ok` once the database is reachable and migrated. For local development the `postgres` Compose profile uses `postgresql+psycopg://app:app@localhost:5432/app`; never reuse that password elsewhere.

## Project Structure

```text
src/app/domain/                 entities, rules, domain events and domain errors
src/app/application/            use cases, ports (Protocol interfaces) and application errors
src/app/adapters/inbound/http/  routers, wire schemas, problem details, middleware, auth, pagination
src/app/adapters/outbound/      port implementations (memory/: todo unit of work, null cache, inline jobs; sql/: PostgreSQL)
src/app/bootstrap/              dishka providers, readiness checks, FastAPI factory
src/app/config/                 Pydantic Settings with environment overrides and code defaults
src/app/core/                   logs, metrics, tracing
compose.yml                     production VPS service
compose.dev.yml                 development override with hot reload and the postgres profile
migrations/, alembic.ini        Alembic environment and revisions (0001_platform, 0002_todos)
```

## CI/CD

`.github/workflows/ci.yml` runs on every push and pull request. The `test` job runs on Ubuntu only because the service targets Linux. Jobs cover formatting, lint, import-linter contracts, strict MyPy, tests with a 95% coverage gate, tests against the lowest allowed direct dependencies, a PostgreSQL integration job (migrations, `alembic check`, live tests), package, docs, and container builds with a container smoke test, a dependency audit, and an image vulnerability scan (CRITICAL/HIGH with an available fix).

`.github/workflows/release.yml` runs on version tags (`v*`) or via `workflow_dispatch`. It runs CI first and checks that the tag matches the project version. Tags then publish an amd64/arm64 image to GHCR and the ProperDocs site to GitHub Pages; manual runs only build and scan the image. Set Pages Source to **GitHub Actions** and allow `v*` tags in the `github-pages` environment.

## Docker and Deployment

For hot reload:

```bash
cp .env.example .env
docker compose -f compose.yml -f compose.dev.yml up --build
```

With the `postgres` profile Compose also starts a development PostgreSQL. For a VPS, set `IMAGE_REF=ghcr.io/OWNER/REPO:0.1.0` and the production settings in `.env`, then run `docker compose pull && docker compose up -d`. Remove `APP_AUTH__DISABLED` from the production `.env`. Set the repository variable `UV_SYNC_EXTRAS` (for example `--extra postgres`, required in production) before tagging, and run `docker compose --profile migrate run --rm migrate` to apply migrations. The service binds to `127.0.0.1:8000` on the host. Put your reverse proxy in front of that address and **block `/metrics`** from public access. See the [deployment guide](docs/deployment.md).

## Using This Template

1. Select **Use this template** on GitHub and clone your new repository.
2. Change the distribution name in `pyproject.toml` and `DISTRIBUTION` in `src/app/bootstrap/http.py`, the project title in README and `properdocs.yml`, `APP_NAME`, and the GitHub URLs. Rename the `app` package only if your project needs a unique import name, and then update `module-name`, imports, import-linter, coverage, MyPy, and documentation generation together.
3. Add your own features (domain, application, adapters, providers), choose component extras, and configure secrets in `.env` or your deployment secret store. Keep `.env` untracked.
4. Configure GitHub Pages to use GitHub Actions. A `v*` tag runs CI (including a container smoke test), checks the tag against the project version, then publishes the docs and a GHCR image; manual release runs only build and scan the image. The VPS pull and Compose restart are manual.

See the [renaming checklist](docs/notes.md#renaming-the-template) for every file that carries the project name.

### Remove the Example Feature

The `todos` feature is meant to be copied, then deleted. When your first real feature exists, remove:

- `src/app/domain/todos/`, `src/app/application/todos/`, `src/app/adapters/inbound/http/todos/`, and `src/app/adapters/outbound/memory/todos.py`
- `src/app/adapters/outbound/sql/todos.py`, `migrations/versions/0002_todos.py` (add a revision that drops the table), `src/app/bootstrap/postgres.py` todo parts, and the todo parts of `tests/integration/`
- `MemoryTodosProvider` and `TodosProvider` in `src/app/bootstrap/ioc.py` and the todo `include_router` lines in `src/app/bootstrap/http.py`
- the todo layer contracts in `pyproject.toml` and `todos` in `FEATURES` in `tests/test_architecture.py`
- `tests/domain/test_todos.py`, `tests/application/test_todos.py`, `tests/adapters/inbound/http/test_todos.py`, `tests/adapters/outbound/memory/test_todos.py`, `tests/contracts/todo_unit_of_work.py`, and the todo routes in the other HTTP tests
- the todo sections in `docs/architecture.md`, `docs/components.md`, `docs/getting_started.md`, `docs/agents/features/todos.md`, and this README

Then run `uv run poe check`.

## Author

Igor Lashkov — rwrotson@yandex.ru
