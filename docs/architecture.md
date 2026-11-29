# Architecture and layer boundaries

The service follows ports and adapters (hexagonal architecture). Business rules live in the domain and application layers, which import only the standard library. Adapters connect them to HTTP and to storage; `app.bootstrap` composes everything with [dishka](https://dishka.readthedocs.io/). The example feature, `todos`, runs on in-memory adapters by default, so the application starts without credentials or external services; setting `APP_POSTGRES__DSN` switches it to PostgreSQL.

## Layers

| Layer | Location | Responsibility | May import |
| --- | --- | --- | --- |
| Domain | `app/domain/` | Entities, value rules and domain events (`Todo`, `TodoEvent`); `DomainError` kinds | Standard library |
| Application | `app/application/` | Use cases, ports (`Protocol` interfaces such as `UnitOfWork`, `Jobs`, `TodoUnitOfWork`), `ApplicationError` kinds | Domain, standard library |
| Inbound adapters | `app/adapters/inbound/` | Drive use cases: the HTTP adapter (`http/`) with wire schemas, problem details, middleware, auth, pagination and routers | Application, domain, `config`, `core` |
| Outbound adapters | `app/adapters/outbound/` | Implement ports: `memory/` (todo unit of work, null cache, inline jobs) and `sql/` (PostgreSQL, extra `postgres`), `redis/` (cache and job state, extra `redis`) and `taskiq.py` (job broker and submission) | Application, domain, `config`, `core` |
| Bootstrap | `app/bootstrap/` | Composition root: dishka providers (`ioc.py`), readiness checks (`readiness.py`), the FastAPI factory (`http.py`) | Everything |
| Configuration | `app/config/` | Typed Pydantic Settings and environment loading | Nothing from the application |
| Operational support | `app/core/` | Logging, Prometheus metrics, OpenTelemetry tracing | Nothing from the application; no FastAPI, Starlette or dishka |

Dependencies point inward: **inbound adapters → application → domain ← outbound adapters**, with `bootstrap` above all of them.

### Rules

- The domain and the application import only the standard library and inner layers. They import no FastAPI, Pydantic, dishka, settings, logging or drivers.
- Inbound and outbound adapters do not import each other. Adapters never import `app.bootstrap`.
- `app.config` and `app.core` import no business, adapter or bootstrap code.
- Platform modules never import a feature. A module belongs to a feature when a package or module on its path carries the feature name (`app/domain/todos/`, `app/adapters/outbound/memory/todos.py`); only feature modules and `app.bootstrap` import them. `tests/test_architecture.py` checks this with grimp (`FEATURES = {"todos"}`) and also checks that the domain and the application import only the standard library.
- A module or package whose name starts with `_` is imported only by modules in the same package and its subpackages.
- A new third-party dependency belongs to the outermost layer that needs it; a driver of an optional component belongs to its extra and is imported lazily so the base install works without it.
- Every package with more than one module has an exhaustive `layers` contract: a new module must be added to it.
- Packages installed only as transitive dependencies are not imported directly.
- Code outside the package imports only public modules: scripts in `docs/` use `app.config.settings`.

Import-linter checks the layer rules with `uv run poe lint-imports`; contracts are in `pyproject.toml`.

## Composition

`app.bootstrap.http:create_app()` builds the FastAPI application. It loads a fresh `Settings` instance unless one is supplied. Each lifespan creates a dishka container with `make_container(settings)` and closes it on shutdown, including after a failed startup, so two applications or two lifespans never share state. dishka's `ContainerMiddleware` opens a request scope for every request; routers declare dependencies as `FromDishka[T]` and use `DishkaRoute`.

`make_container()` assembles providers:

| Provider | Scope | Provides |
| --- | --- | --- |
| `PlatformProvider` | app | `Settings` (from context), `Authenticator`, `ReadinessProbe` |
| `MemoryTodosProvider` | app / request | `MemoryTodoStore`, `TodoUnitOfWork`, `TodoCache`, `TodoSummaryJobs` |
| `RedisProvider` | app | Only when `settings.redis` is set (lazy import): Redis client, `TodoCache` (replacing `NullCache`), `redis` readiness check |
| `JobsProvider` | app | Only when `settings.jobs` is set (lazy import): `JobsRuntime` (Taskiq broker), `TodoSummaryJobs` (`RedisJobs`, replacing `InlineJobs`), `jobs` readiness check |
| `PostgresProvider` | app / request | Only when `settings.postgres` is set (lazy import): engine, sessionmaker, session, `TodoUnitOfWork` (replacing the memory one), `postgres` readiness check |
| `TodosProvider` | request | Todo use cases |

Extra providers passed to `make_container(settings, *extra)` override earlier ones; tests use this to replace a component.

## A request through the layers

1. `RequestMiddleware` (`app/adapters/inbound/http/middleware.py`) binds the request ID, and `ContainerMiddleware` opens the request scope.
2. A router in `app/adapters/inbound/http/todos/` validates the body with a Pydantic wire schema, authenticates through `CurrentPrincipal`, checks a scope with `principal.require(...)`, and calls a use case resolved with `FromDishka`.
3. The use case (`app/application/todos/use_cases.py`) applies domain rules (`Todo.create`, `Todo.complete`) and uses ports. It does not know which adapter implements them.
4. The adapter (`app/adapters/outbound/memory/todos.py` or `sql/todos.py`) stages changes until the use case commits.
5. The router maps the domain result to a response schema. Expected failures propagate as exceptions and are rendered as problem details.

## Errors

Domain and application errors are rendered by `app/adapters/inbound/http/errors.py` as RFC 9457 `application/problem+json` responses with a machine-readable `code`. The `ERRORS` table maps a base class to a status and code; subclasses inherit the entry of their nearest mapped base class.

| Error | Layer | HTTP status | `code` |
| --- | --- | --- | --- |
| `InvalidInputError` | domain | 422 | `INVALID_INPUT` |
| `InvalidStateError` | domain | 409 | `INVALID_STATE` |
| `NotFoundError` | application | 404 | `NOT_FOUND` |
| `ConflictError` | application | 409 | `CONFLICT` |
| `DependencyUnavailableError` | application | 503 | `UNAVAILABLE` |
| `UnauthenticatedError` | HTTP adapter | 401 | `UNAUTHENTICATED` |
| `ForbiddenError` | HTTP adapter | 403 | `FORBIDDEN` |

Request validation failures return 422 `INVALID_INPUT` with an `errors` list, other HTTP exceptions keep their status (`code` is the status name, such as `NOT_FOUND`), and unhandled exceptions return a generic 500 `INTERNAL`. Define feature errors as subclasses of these kinds (`TodoNotFoundError`, `TodoVersionConflictError`); add a row to `ERRORS` only for a new kind.

## Authentication

Routes depend on `CurrentPrincipal`, which asks the `Authenticator` for a `Principal(subject, scopes)`. By default the `RejectingAuthenticator` fails closed with 401. With `APP_AUTH__DISABLED=true` the `LocalAuthenticator` returns the `local` principal with every scope; `Settings` rejects this switch when `APP_ENVIRONMENT=production`. Todo routes require `todos:read` or `todos:write`, and summary jobs require `jobs:manage`.

## Transactions and idempotency

- A use case decides which operations form one transaction: it enters the unit of work, stages changes and events, and calls `commit()`. Leaving the block without a commit discards everything. Repositories never commit.
- `CreateTodo` is idempotent by the client-chosen UUID: a retry with the same content returns the stored todo (HTTP 200 instead of 201); the same ID with other content raises `TodoIdConflictError` (409).
- `CompleteTodo` takes the `expected_version` the client saw. A different current version raises `TodoVersionConflictError` (409); `replace()` checks the version again when it stages the change, so a concurrent update cannot be overwritten. After the commit, the cache entry is invalidated.
- `ListTodos` fetches `limit + 1` items so `paginate()` can report `has_more` without a count query.
- Events (`TodoEvent`) are staged in the same unit of work as the change they describe. The in-memory unit of work keeps them in `MemoryTodoStore.events`.
- `SQLUnitOfWork` (`app/adapters/outbound/sql/unit_of_work.py`) begins a database transaction on entry, rolls it back on exit unless the use case committed, and writes outbox rows through `stage()` with the current trace context. Rows are staged only when an events component is configured, so a deployment without a relay does not grow the outbox; no such component exists yet, so `PostgresProvider` passes `stage_events=False`. The `outbox` and `event_quarantine` tables are still created by the platform migration.
- `SQLTodoRepository.insert()` uses `INSERT ... ON CONFLICT DO NOTHING RETURNING id` and `replace()` an `UPDATE ... WHERE version = :expected RETURNING id`, so idempotency and optimistic concurrency hold under concurrent requests. Statements run in the unit of work's transaction, so `get()` and `page()` see its own changes.
- Summary jobs are addressed by a client-chosen UUID and owned by the principal's subject. `InlineJobs` runs the job when it is requested, each run in its own request scope; jobs of another owner are reported as missing. With `APP_JOBS__*` configured, `RedisJobs` records the job in Redis (owner, status, result, TTL) and submits a Taskiq task under a short submission lease, so a retried request submits once; the worker (`app.bootstrap.jobs:broker`) claims a run lease, retries the computation, stores the result and counts `app_jobs_total`. The trace context travels in the task arguments. The agent guide is `docs/agents/features/jobs.md`.

## Readiness

`/live` never checks dependencies. `/ready` and `/metrics` call `Readiness.status()` (`app/bootstrap/readiness.py`), which runs every named `DependencyCheck` concurrently with `APP_READINESS_TIMEOUT`, reuses the result for `APP_READINESS_CACHE_TTL` seconds, and sets the `app_dependency_available` gauge. Every enabled component contributes its own `DependencyCheck`s (dishka `collect`), so several components are checked together. The in-memory defaults have no checks, so `/ready` returns `{"status": "ok", "dependencies": {}}`; with PostgreSQL configured the `postgres` check runs `SELECT 1 FROM alembic_version`, so an unmigrated database is reported unavailable (503); `redis` pings Redis and `jobs` connects the broker the API submits to. A dependency outage affects `/ready`, never `/live` or process startup.

## Adding a feature

- Domain: entities and rules in `app/domain/<feature>/`, raising `InvalidInputError` or `InvalidStateError`.
- Application: ports in `app/application/<feature>/ports.py` and use cases in `use_cases.py`. Express ports in domain terms, without driver types.
- Adapters: an in-memory implementation in `app/adapters/outbound/memory/<feature>.py` (and an SQL one in `sql/<feature>.py` with a migration), a router package in `app/adapters/inbound/http/<feature>/`.
- Bootstrap: providers in `app/bootstrap/ioc.py` and `include_router` in `app/bootstrap/http.py`.
- Add the feature name to `FEATURES` in `tests/test_architecture.py`, the new modules to the import-linter layer contracts, and a contract test for each port with more than one adapter in `tests/contracts/`.

## Background work

Tasks created during a request inherit its context, including the structlog `request_id`. Start lifespan-scoped tasks with `context=contextvars.Context()` so request IDs do not leak into their logs:

```python
task = asyncio.create_task(worker(), context=contextvars.Context())
```
