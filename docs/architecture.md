# Architecture and layer boundaries

The service follows ports and adapters (hexagonal architecture). Business rules live in the domain and application layers, which import only the standard library. Adapters connect them to HTTP, the command line and storage; `app.bootstrap` composes everything with [dishka](https://dishka.readthedocs.io/). The example feature, `todos`, runs on in-memory adapters by default, so the application starts without credentials or external services; setting `APP_POSTGRES__DSN` switches it to PostgreSQL.

## Layers

| Layer | Location | Responsibility | May import |
| --- | --- | --- | --- |
| Domain | `app/domain/` | Entities, value rules and domain events (`Todo`, `TodoEvent`); `DomainError` kinds | Standard library |
| Application | `app/application/` | Use cases, ports (`Protocol` interfaces such as `UnitOfWork`, `Jobs`, `TodoUnitOfWork`), `ApplicationError` kinds | Domain, standard library |
| Inbound adapters | `app/adapters/inbound/` | Drive use cases: the HTTP adapter (`http/`) with REST routers, the optional GraphQL schema, wire schemas, problem details, middleware, auth and pagination; the operator CLI (`cli/`); event consumers (`events/`) | Application, domain, `messaging`, `wire`, `config`, `core` |
| Outbound adapters | `app/adapters/outbound/` | Implement ports: `memory/` (todo unit of work, null cache, inline jobs) and `sql/` (PostgreSQL, extra `postgres`), `redis/` (cache and job state, extra `redis`), `mongo/` (todo history, extra `mongodb`) and `taskiq.py` (job broker and submission) | Application, domain, `messaging`, `wire`, `config`, `core` |
| Messaging | `app/adapters/messaging/` | The `Transport` port and `Delivery`, Kafka and RabbitMQ transports (FastStream, extras `kafka`, `rabbitmq`) | `config`, `core` |
| Wire contracts | `app/adapters/wire/` | Published event payloads (`TodoEventData`, Pydantic, `schema_version`) shared by producers and consumers | Domain |
| Bootstrap | `app/bootstrap/` | Composition root: dishka providers (`ioc.py`), readiness checks (`readiness.py`), the FastAPI factory (`http.py`), the CLI (`cli.py`), workers | Everything |
| Configuration | `app/config/` | Typed Pydantic Settings and environment loading | Nothing from the application |
| Operational support | `app/core/` | Logging, Prometheus metrics, OpenTelemetry tracing | Nothing from the application; no FastAPI, Starlette or dishka |

Dependencies point inward: **inbound adapters → application → domain ← outbound adapters**, with `bootstrap` above all of them.

### Rules

- The domain and the application import only the standard library and inner layers. They import no FastAPI, Pydantic, dishka, settings, logging or drivers.
- Inbound and outbound adapters do not import each other; both may use `adapters.messaging` and `adapters.wire`, which import neither of them nor each other. Adapters never import `app.bootstrap`.
- `app.config` and `app.core` import no business, adapter or bootstrap code.
- Platform modules never import a feature. A module belongs to a feature when a package or module on its path carries the feature name or starts with it and an underscore (`app/domain/todos/`, `app/adapters/outbound/memory/todos.py`, `app/adapters/outbound/mongo/todos_history.py`); only feature modules and `app.bootstrap` import them. `tests/test_architecture.py` checks this with grimp (`FEATURES = {"todos"}`) and also checks that the domain and the application import only the standard library.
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
| `MongoProvider` | app / request | Only when `settings.mongodb` and `settings.events` are set (lazy import): Mongo client, `TodoHistory` (`MongoTodoHistory`, creates its indexes on first use), `GetHistory`, `RecordHistory`, `mongodb` readiness check |
| `TodosProvider` | request | Todo use cases |

Event workers (`app/bootstrap/workers.py`) add `EventsProvider` (`app/bootstrap/events.py`): the broker `Transport`, the `Outbox`, the `SQLQuarantine` and the `events` readiness check. The API never installs it, so its `/ready` does not depend on the broker.

Extra providers passed to `make_container(settings, *extra)` override earlier ones; tests use this to replace a component.

## Driving adapters

HTTP (REST and, when enabled, GraphQL), the operator CLI and the event consumers are separate inbound adapters over the same use cases: none of them contains business rules, and each resolves the use cases it needs from a dishka container. They are independent packages (`http/`, `cli/`, `events/`), so a CLI command never imports HTTP code. They differ only in how they obtain a container and who they trust:

| Adapter | Container | Caller identity | Errors |
| --- | --- | --- | --- |
| REST (`http/todos/rest.py`) | the lifespan container, one request scope per request | `CurrentPrincipal`, scope per route | `ERRORS` table: status and `code` as problem details |
| GraphQL (`http/graphql.py`, `http/todos/graphql.py`) | the lifespan container, one request scope per resolver (fields of one query run concurrently, so they cannot share a unit of work) | the same `Authenticator` and scopes through `Context.require()` | the same `ERRORS` table (`error_kind`): `extensions.code`, generic message for `INTERNAL` |
| CLI (`cli/`, `bootstrap/cli.py`) | a new container per command from `make_container(settings)`, without `api_providers()` | none: a trusted operator tool | codes from its own small table mapped to exit codes 1, 3 and 70 (a test keeps it in step with `ERRORS`) |
| Events (`events/`) | worker container, one request scope per message | none | retry, quarantine |

GraphQL and the CLI import their libraries (Strawberry, Typer) only in their own modules; `bootstrap/http.py` imports the GraphQL modules inside `create_app()` only when `APP_GRAPHQL__ENABLED` is set, so the base install loads neither.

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

Routes depend on `CurrentPrincipal`, which asks the `Authenticator` for a `Principal(subject, scopes)`. By default the `RejectingAuthenticator` fails closed with 401. With `APP_AUTH__DISABLED=true` the `LocalAuthenticator` returns the `local` principal with every scope; `Settings` rejects this switch when `APP_ENVIRONMENT=production`. With `APP_AUTH__ISSUER`, `JWKS_URL` and `AUDIENCE` set, `JWTProvider` (`app/bootstrap/auth.py`, installed by `api_providers()` for the API only) replaces the authenticator with `JWTVerifier` (`app/adapters/inbound/http/jwt_verifier.py`): RS256 only, required `iss`, `aud`, `sub` and `exp`, scopes from the space-separated `scope` claim, keys from a cached JWKS. An invalid token is 401 (`UNAUTHENTICATED`, `WWW-Authenticate: Bearer`), a missing scope 403 (`FORBIDDEN`), and a JWKS failure raises `DependencyUnavailableError` (503, `UNAVAILABLE`); the `auth` readiness check fetches the JWKS. GraphQL queries and mutations use the same bearer token, `Authenticator` and scopes, and report failures as `errors[].extensions.code` (HTTP status 200). The CLI skips authentication. Todo routes (including history) require `todos:read` or `todos:write`, and summary jobs require `jobs:manage`.

## Transactions and idempotency

- A use case decides which operations form one transaction: it enters the unit of work, stages changes and events, and calls `commit()`. Leaving the block without a commit discards everything. Repositories never commit.
- `CreateTodo` is idempotent by the client-chosen UUID: a retry with the same content returns the stored todo (HTTP 200 instead of 201); the same ID with other content raises `TodoIdConflictError` (409).
- `CompleteTodo` takes the `expected_version` the client saw. A different current version raises `TodoVersionConflictError` (409); `replace()` checks the version again when it stages the change, so a concurrent update cannot be overwritten. After the commit, the cache entry is invalidated.
- `ListTodos` fetches `limit + 1` items so `paginate()` can report `has_more` without a count query.
- Events (`TodoEvent`) are staged in the same unit of work as the change they describe. The in-memory unit of work keeps them in `MemoryTodoStore.events`.
- `SQLUnitOfWork` (`app/adapters/outbound/sql/unit_of_work.py`) begins a database transaction on entry, rolls it back on exit unless the use case committed, and writes outbox rows through `stage()` with the current trace context. Rows are staged only when the events component is configured (`APP_EVENTS__*`; `PostgresProvider` passes `stage_events=settings.events is not None`), so a deployment without a relay does not grow the outbox. The payload is the published `TodoEventData` contract. The `outbox` and `event_quarantine` tables are created by the platform migration either way.
- `SQLTodoRepository.insert()` uses `INSERT ... ON CONFLICT DO NOTHING RETURNING id` and `replace()` an `UPDATE ... WHERE version = :expected RETURNING id`, so idempotency and optimistic concurrency hold under concurrent requests. Statements run in the unit of work's transaction, so `get()` and `page()` see its own changes.
- Summary jobs are addressed by a client-chosen UUID and owned by the principal's subject. `InlineJobs` runs the job when it is requested, each run in its own request scope; jobs of another owner are reported as missing. With `APP_JOBS__*` configured, `RedisJobs` records the job in Redis (owner, status, result, TTL) and submits a Taskiq task under a short submission lease, so a retried request submits once; the worker (`app.bootstrap.jobs:broker`) claims a run lease, retries the computation, stores the result and counts `app_jobs_total`. The trace context travels in the task arguments. The agent guide is `docs/agents/features/jobs.md`.

## Events

Events leave the service through a transactional outbox:

1. A use case stages a `TodoEvent` in its unit of work; `SQLTodoUnitOfWork` writes it as an `outbox` row (state `pending`, the W3C trace context of the request) in the same transaction as the todo change. Either both commit or neither does.
2. The relay (`python -m app.bootstrap.workers relay`) claims due rows in batches of 10 with `SELECT ... FOR UPDATE SKIP LOCKED` and a 30 s lease token, publishes each one in a span continuing the staged trace (`deliver()` in `app/adapters/outbound/sql/outbox.py`), and records the result only if it still holds the lease: `delivered`, `pending` again with exponential backoff (2^attempts s, at most 300 s), or `failed` after `APP_EVENTS__PUBLISH_ATTEMPTS`. `retry-event UUID` resets a failed row.
3. The broker (`Transport`: Kafka keyed by todo ID with `acks=all`, or a durable RabbitMQ queue with publisher confirms) carries the message with its ID and trace headers.
4. A consumer (`EventConsumer` in `app/adapters/inbound/events/consumer.py`, one worker per entry of `CONSUMERS`) runs its handler and acknowledges afterwards. `DependencyUnavailableError` is retried with backoff up to `APP_EVENTS__DELIVERY_ATTEMPTS`; an invalid payload (`ValidationError`), a `ConflictError`, any other handler error or exhausted retries put the message in `event_quarantine` and acknowledge it; on shutdown an unfinished message is released for redelivery.

Delivery is therefore at least once, and every consumer must be idempotent. The history projection (`MongoTodoHistory`) uses unique indexes on the event ID and on todo ID plus version: replaying an identical event is a no-op, and a different event in the same slot is a conflict. Timestamps are truncated to milliseconds, MongoDB's precision, so replays compare equal.

## Readiness

`/live` never checks dependencies. `/ready` and `/metrics` call `Readiness.status()` (`app/bootstrap/readiness.py`), which runs every named `DependencyCheck` concurrently with `APP_READINESS_TIMEOUT`, reuses the result for `APP_READINESS_CACHE_TTL` seconds, and sets the `app_dependency_available` gauge. Every enabled component contributes its own `DependencyCheck`s (dishka `collect`), so several components are checked together. The in-memory defaults have no checks, so `/ready` returns `{"status": "ok", "dependencies": {}}`; with PostgreSQL configured the `postgres` check runs `SELECT 1 FROM alembic_version`, so an unmigrated database is reported unavailable (503); `redis` pings Redis, `jobs` connects the broker the API submits to, and `mongodb` pings MongoDB. Event workers check their own subset (`postgres` and `events`, plus `mongodb` for `history`) and report it through a readiness file instead of HTTP. A dependency outage affects `/ready`, never `/live` or process startup.

## Adding a feature

- Domain: entities and rules in `app/domain/<feature>/`, raising `InvalidInputError` or `InvalidStateError`.
- Application: ports in `app/application/<feature>/ports.py` and use cases in `use_cases.py`. Express ports in domain terms, without driver types.
- Adapters: an in-memory implementation in `app/adapters/outbound/memory/<feature>.py` (and an SQL one in `sql/<feature>.py` with a migration), a router package in `app/adapters/inbound/http/<feature>/`.
- Bootstrap: providers in `app/bootstrap/ioc.py` and `include_router` in `app/bootstrap/http.py`.
- Events: a wire contract in `app/adapters/wire/<feature>.py`, staged by the feature's SQL unit of work; a consumer is a handler in `app/adapters/inbound/events/<feature>.py` plus an entry in `CONSUMERS` (`app/bootstrap/workers.py`). See `docs/agents/features/events.md`.
- Add the feature name to `FEATURES` in `tests/test_architecture.py`, the new modules to the import-linter layer contracts, and a contract test for each port with more than one adapter in `tests/contracts/`.

## Background work

Tasks created during a request inherit its context, including the structlog `request_id`. Start lifespan-scoped tasks with `context=contextvars.Context()` so request IDs do not leak into their logs:

```python
task = asyncio.create_task(worker(), context=contextvars.Context())
```
