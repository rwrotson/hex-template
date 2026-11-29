# AGENTS.md

A GitHub template for a hexagonal (ports and adapters) FastAPI service with dishka dependency injection, in-memory default adapters, Prometheus metrics, and optional OpenTelemetry tracing.

Distribution name: `hex-app` | Python package: `app` | Environment prefix: `APP_`

## Load instructions by path

For each area of the task, mirror its repo-relative path under [docs/agents](docs/agents/) and read the matching guide before editing: for `src/app/adapters/outbound/memory/todos.py`, read the [adapters guide](docs/agents/src/app/adapters.md). For any code change, also read [docs/architecture.md](docs/architecture.md); for any Python change, read the [Python style guide](docs/agents/python-style.md). A feature that spans layers gets its own `docs/agents/features/<name>.md`, read alongside the layer guides. The [Read when](#read-when) table lists every guide.

## Commands

This project uses [uv](https://docs.astral.sh/uv/) for package management; Python 3.14+ is required.

```bash
uv sync --all-extras --all-groups
uv run poe serve
uv run poe check            # fmt-check, lint, lint-imports, typecheck, test (95% branch coverage)
uv run poe quick            # lint, lint-imports, typecheck (no formatting check or tests)
uv run poe test-fast        # pytest without coverage, parallel, random order
uv run poe test-live        # tests/integration (--live); needs APP_POSTGRES__DSN, other services by their APP_* variables
uv run poe fmt              # ruff format . (rewrites files)
uv run poe migrate          # alembic upgrade head
uv run poe audit            # pip-audit over locked dependencies
uv run --all-extras --group docs properdocs build --strict
uv run python -m app.bootstrap.workers relay|history|retry-event UUID   # event workers (extras postgres + kafka or rabbitmq, mongodb)
uv run taskiq worker app.bootstrap.jobs:broker --workers 1              # job worker (extra redis)
uv run hex-app todos list   # operator CLI (extra cli)
APP_ENV_FILE=deploy/dev/full.env docker compose -f compose.yml -f compose.dev.yml --profile full up --build --wait   # whole dev stack
docker build --target production [--build-arg UV_SYNC_EXTRAS="--all-extras"] .
```

Other tasks: `fmt-check`, `lint`, `lint-imports`, `typecheck`, `test`, `docs`.

If the default uv cache is not writable (for example, in an agent sandbox) and dependencies are synced, run `UV_CACHE_DIR=<writable tmp dir> uv run --offline poe check`. A failed loopback request from a sandbox does not prove that a local server is down.

## Change Workflow

- Inspect `git status` before editing. Preserve existing uncommitted changes and limit edits to the requested task.
- When working from an active staged plan in `docs/plans/`, read it before work, implement only the first incomplete stage, append dated evidence, and stop at the stage boundary. Delete a plan once all its stages are done.
- Run `uv run poe check` after application code changes. After documentation, `properdocs.yml`, or public docstring changes, also run `uv run --all-extras --group docs properdocs build --strict`.
- The Claude Code hooks in `.claude/` run `ruff format` and `ruff check --fix` on the Python file just edited (an intentional edit) and, at Stop, run `poe quick` when Python files changed during the turn; they do not replace `poe check`.
- Use non-rewriting checks (`poe fmt-check`, `poe lint`) for verification; run formatters or `--fix` only when intentionally editing files. Pre-commit's Ruff hooks rewrite files.
- Report which checks ran, which were skipped, and why. Without `APP_POSTGRES__DSN`, report integration tests as not run (they are collected only by `poe test-live`), not as verified. `poe test-fast` is not the full CI suite: it skips coverage, and CI also runs the lowest-dependency job, a migrated PostgreSQL integration job, package, docs, and container builds, and security scans.
- When changing settings, endpoints, component extras, or deployment, update `.env.example`, README, and the docs.
- Add an Alembic revision for every ORM schema change and verify it as described in the [migrations guide](docs/agents/migrations.md).

## Commit Handoff

- Do not create or amend commits on the user's behalf.
- After completing and verifying a meaningful, self-contained part of the work, pause before starting the next part.
- At each pause, send the user a one-line English Conventional Commit message for the completed work. Resume when the user asks you to continue.

## Layers

```
bootstrap    src/app/bootstrap/          composition root: dishka providers, readiness, FastAPI factory, workers
adapters     src/app/adapters/inbound/   driving adapters (http/: REST and GraphQL routers, problem details, auth; cli/: operator CLI; events/: consumers)
             src/app/adapters/outbound/  driven adapters implementing ports (memory/, sql/, redis/, mongo/)
             src/app/adapters/messaging/ broker Transport port and Kafka/RabbitMQ transports
             src/app/adapters/wire/      published event contracts
application  src/app/application/        use cases, ports (Protocol interfaces), application errors
domain       src/app/domain/             entities, rules, domain events, domain errors
config       src/app/config/             Pydantic Settings and environment loading
core         src/app/core/               logging, metrics, tracing
```

Dependencies point inward: inbound adapters → application → domain ← outbound adapters; `app.bootstrap` composes them. The rules are in [docs/architecture.md](docs/architecture.md); `uv run poe lint-imports` and `tests/test_architecture.py` enforce them.

## Invariants

- Do not lower coverage thresholds, disable checks, relax import-linter contracts, or add lint and type suppressions solely to pass CI. Explain necessary suppressions at the affected line.
- The domain and the application import only the standard library: no FastAPI, Pydantic, dishka, settings, logging, or drivers. Inbound and outbound adapters never import each other or `app.bootstrap`. `app.config` and `app.core` import no business or adapter code.
- Platform modules never import a feature module; only the feature's own packages and `app.bootstrap` do (`FEATURES` in `tests/test_architecture.py`).
- Every port has an in-memory adapter. The default application must start and pass `/live` and `/ready` without credentials or an external service. A backend outage affects `/ready`, not `/live` or process startup.
- Authentication fails closed: API routes return 401 unless an authenticator is configured. `APP_AUTH__DISABLED=true` is for development and is rejected in production.
- Keep mutable settings and component state scoped to the application lifespan (the dishka container) or request. Tests must pass in random order without depending on process-wide state.
- Expected failures raise a `DomainError` or `ApplicationError` subclass; `app/adapters/inbound/http/errors.py` renders them as RFC 9457 problem details with a `code`.
- Use cases own transaction boundaries: they commit the unit of work; repositories never commit.
- Tests never use the network, except `tests/integration/` under `--live`, which connects to the PostgreSQL database named by `APP_POSTGRES__DSN` and, when their variables are set, to Redis, MongoDB, Kafka, RabbitMQ and Keycloak.
- Only workers connect to the event broker; the API writes to the outbox and its `/ready` ignores the broker. A component is enabled by its extra and settings section; its driver is imported lazily from `app.bootstrap` and the base install loads none of them.
- Every secret setting is a `SecretStr` and gets step-by-step instructions in a README "Credentials" section in the same change; secrets stay out of logs and reprs.
- Code, docs, comments, and commit messages are in English.
- Keep the user's `.env` and secrets untracked.

## Read when

| Task | Read |
| --- | --- |
| Any code change | [docs/architecture.md](docs/architecture.md) (layers, request flow, transactions) |
| Any Python change (imports, typing, formatting, docstrings, comments) | [Python style guide](docs/agents/python-style.md) |
| Working in `src/app/domain/` | [Domain guide](docs/agents/src/app/domain.md) |
| Working in `src/app/application/` | [Application guide](docs/agents/src/app/application.md) |
| Working in `src/app/adapters/`, adding an adapter or component | [Adapters guide](docs/agents/src/app/adapters.md) |
| Working in `src/app/bootstrap/` (providers, readiness, app factory) | [Bootstrap guide](docs/agents/src/app/bootstrap.md) |
| Working on the `todos` feature in any layer | [Todos feature guide](docs/agents/features/todos.md) |
| Working in `src/app/config/`, settings, `.env.example` | [Config guide](docs/agents/src/app/config.md) |
| Working in `src/app/core/` (logging, metrics, tracing) | [Core guide](docs/agents/src/app/core.md) |
| Outbox, relay, consumers, brokers, MongoDB history, `bootstrap/workers.py` | [Events feature guide](docs/agents/features/events.md) |
| Working in `tests/` | [Test guide](docs/agents/tests.md) |
| Working in `docs/`, `properdocs.yml`, or public docstrings | [Docs guide](docs/agents/docs.md) |
| Redis cache, Taskiq jobs, the worker, `app_jobs_total` | [Jobs guide](docs/agents/features/jobs.md) |
| ORM models, `migrations/`, Alembic | [Migrations guide](docs/agents/migrations.md) |
| Dependencies, extras, `pyproject.toml`, `uv.lock` | [Dependency guide](docs/agents/pyproject.md) |
| CI, releases, Dependabot | [GitHub guide](docs/agents/github.md) |
| Dockerfile, Compose, VPS deployment | [Deployment guide](docs/agents/deployment.md) |
| Enabling or removing a component | [docs/components.md](docs/components.md#enable-or-remove-a-component) |
| Adding a feature | [docs/adding_a_feature.md](docs/adding_a_feature.md) |
| Renaming the template | [Renaming checklist](docs/notes.md#renaming-the-template) |
