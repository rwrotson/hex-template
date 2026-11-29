# Adapters

- `src/app/adapters/inbound/` drives use cases; `src/app/adapters/outbound/` implements ports. The two never import each other, and neither imports `app.bootstrap`. Adapters may use `app.config` and `app.core`.
- Adapters that implement a port inherit from it explicitly (`MemoryTodoUnitOfWork(TodoUnitOfWork)`) and mark methods with `@override`, so MyPy checks the signatures.

## HTTP (`inbound/http/`)

- `problems.py`: the `Problem` model (RFC 9457 plus `code`), `problem()` and `problem_response()`.
- `errors.py`: the `ERRORS` table maps error kinds to status and `code` by MRO; `register_error_handlers()`; `problem_responses()` documents statuses in OpenAPI. Routers raise errors instead of catching them.
- `middleware.py`: `RequestMiddleware` sets the request ID and security headers, writes the access log (route templates; `/live`, `/ready`, `/metrics` are quiet), and renders unhandled errors as a 500 `INTERNAL` problem, logged once.
- `auth.py`: `Principal(subject, scopes).require(scope)`, the `Authenticator` port, `RejectingAuthenticator` (default, 401), `LocalAuthenticator` (`APP_AUTH__DISABLED`), and the `CurrentPrincipal` dependency.
- `health.py`: `/live`, `/ready` and `/metrics` over the `ReadinessProbe` port; `/live` never touches dependencies.
- `pagination.py`: `Offset`, `Limit`, `Page[T]` and `paginate()`.
- Feature routers live in `http/<feature>/`, use `route_class=DishkaRoute` and `FromDishka[UseCase]`, require a scope on every route, and map domain objects to response schemas. Wire schemas forbid unknown fields; business validation stays in the domain.
- Test status codes, response schemas, problem details and authentication in `tests/adapters/inbound/http/`. See the [test guide](../../tests.md).

## Outbound (`outbound/`)

- `memory/` backs every port by default: `todos.py` (`MemoryTodoStore`, unit of work staging todos and events until commit), `cache.py` (`NullCache`), `jobs.py` (`InlineJobs`, runs a job when requested and hides other owners' jobs).
- `sql/` (extra `postgres`): `base.py` (`Base`), `outbox.py` (`OutboxRow`, `QuarantineRow`), `unit_of_work.py` (`SQLUnitOfWork`: begins on enter, rolls back on exit unless committed, `stage()` writes an outbox row with the OpenTelemetry trace context), `todos.py` (`TodoRow`, `SQLTodoRepository`, `SQLTodoUnitOfWork`). Inserts use `ON CONFLICT DO NOTHING RETURNING`, replaces check the version in the `WHERE` clause, and every statement runs under `observe_database_operation`. `stage_events` is a constructor flag: staging happens only when an events component is configured (bootstrap sets it; always off until the events component exists). Rows are mapped through `to_domain()`; domain code never sees SQLAlchemy types.
- `redis/` (extra `redis`): `cache.py` (`JsonCache[K, V]`: best-effort, failures and corrupt entries read as misses and are logged) and `jobs.py` (`RedisJobs`: owner-scoped state, a 15 s submission lease, a 60 s run lease, results kept for `ttl`; four Lua scripts `RESERVE`, `CONFIRM`, `CLAIM`, `FINISH`; `request`/`get` implement the `Jobs` port, `run` is the worker side). Redis errors become `DependencyUnavailableError`; another owner's job is `NotFoundError`.
- `taskiq.py` (extra `redis`, `rabbitmq` for the transport): `make_broker()` picks the Redis stream or RabbitMQ broker (drivers imported on demand) and `TaskiqSubmitter` registers a job kind, enqueues it with the OpenTelemetry context in the task arguments, extracts it in the worker, counts `app_jobs_total` and connects the broker lazily. It knows nothing about dishka; bootstrap supplies the `Run` callable.
- A component adapter (database, cache, broker) gets its own package, imports its driver only there, and belongs to an extra. Client creation must not require a reachable server; an outage affects `/ready` only. Add its readiness check in `app.bootstrap`.
- Test Redis adapters against the scripted `tests/adapters/outbound/redis/fakes.py` (`FakeRedis`: `eval` replays codes; do not add fakeredis) and Taskiq with `InMemoryBroker`; Lua behaviour belongs in `tests/integration/test_redis.py`. Test SQL adapters without a database against `tests/adapters/outbound/sql/fakes.py` (a recording session; statements are compiled for PostgreSQL and asserted), and against PostgreSQL in `tests/integration/`.
- Behavior shared by every implementation of a port belongs in `tests/contracts/`; run it against each adapter.
