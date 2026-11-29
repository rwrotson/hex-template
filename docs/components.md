# Components

Every port has an in-memory adapter, so the application starts and serves the todos API without any external service. These defaults keep state in the process: data is lost on restart and is not shared between replicas.

| Port | Default adapter | Behavior |
| --- | --- | --- |
| `TodoUnitOfWork` | `MemoryTodoUnitOfWork` | Stages todos and events until commit; committed state lives in one `MemoryTodoStore` per application lifespan |
| `TodoCache` | `NullCache` | Caches nothing; every read goes to the unit of work |
| `TodoSummaryJobs` | `InlineJobs` | Runs the summary when it is requested and keeps the result in process memory |
| `Authenticator` | `RejectingAuthenticator` | Rejects every request with 401; `APP_AUTH__DISABLED=true` selects `LocalAuthenticator` for development |

Opt-in components replace these adapters through providers in `app/bootstrap/ioc.py`. Each one is an optional extra enabled by its settings section, and each adds named readiness checks:

| Component | Replaces | Status |
| --- | --- | --- |
| PostgreSQL unit of work and migrations (`postgres` extra, `APP_POSTGRES__DSN`) | `MemoryTodoUnitOfWork` | Available |
| Redis cache and Taskiq jobs (`redis` extra, `APP_REDIS__DSN`, `APP_JOBS__*`; `rabbitmq` extra for the RabbitMQ transport) | `NullCache`, `InlineJobs` | Available |
| Transactional outbox, event relay and consumers (`kafka` or `rabbitmq` extra, `APP_EVENTS__*`) | No outbox rows | Available |
| MongoDB todo history projection (`mongodb` extra, `APP_MONGODB__DSN`, requires events) | No history route | Available |
| JWT verification against a JWKS endpoint (`jwt` extra, `APP_AUTH__ISSUER`, `JWKS_URL`, `AUDIENCE`; API only) | `RejectingAuthenticator` | Available |
| GraphQL endpoint at `/graphql` (`graphql` extra, `APP_GRAPHQL__ENABLED`) | No GraphQL route | Available |
| Operator CLI `hex-app` (`cli` extra) | — (nothing replaced) | Available |

## JWT authentication

Install the `jwt` extra (`uv sync --extra jwt`) and set `APP_AUTH__ISSUER`, `APP_AUTH__JWKS_URL` and `APP_AUTH__AUDIENCE` together (a partial set, or combining them with `APP_AUTH__DISABLED`, is a settings error). `JWTProvider` then provides an httpx client owned by the application scope (closed on shutdown), a `JWTVerifier` as the `Authenticator` and the `auth` readiness check, for the API only: workers never install it. The verifier accepts RS256 only, requires `iss`, `aud`, `sub` and `exp`, reads the space-separated `scope` claim and verifies against the JWKS, which it fetches on first use, refreshes after `APP_AUTH__JWKS_MAX_AGE` (300 s) and, at most every `APP_AUTH__JWKS_UNKNOWN_KEY_INTERVAL` seconds (2 s), when a token names an unknown `kid`. Invalid tokens give 401, missing scopes 403 and an unreachable or unusable JWKS 503. A failed `/ready` check keeps the cached keys, so tokens signed by them keep working until they age out.

The `keycloak` Compose profile (`compose.dev.yml`, realm `deploy/keycloak/realm.json`) provides a development issuer; see the README "Authentication" section for the token request. Its client secret is public and development-only. It is not part of CI because the realm import takes about a minute; `tests/integration/test_keycloak.py` covers it when the `APP_AUTH__` variables point at a running profile.

## PostgreSQL

Install the `postgres` extra (`uv sync --extra postgres`) and set `APP_POSTGRES__DSN=postgresql+psycopg://user:password@host:5432/db`. `SQLTodoUnitOfWork` then replaces the in-memory unit of work: todos persist, creation stays idempotent by ID (`ON CONFLICT DO NOTHING`), and completion is a versioned `UPDATE`. The engine is created at startup without connecting; the pool is configured with `APP_POSTGRES__POOL_SIZE`, `MAX_OVERFLOW`, `POOL_TIMEOUT` and `CONNECT_TIMEOUT`.

Apply the schema before starting the application: `uv run poe migrate` (Alembic, `migrations/`), or the `migrate` Compose service in deployment. Revision `0001_platform` creates the `outbox` and `event_quarantine` tables used by the events component, `0002_todos` the `todos` table. `/ready` reports `postgres` as `ok` only when `alembic_version` is readable, so an unmigrated or unreachable database returns 503 from `/ready` while `/live` and process startup are unaffected. `APP_ENVIRONMENT=production` requires the PostgreSQL settings. Outbox rows are staged only when the events component is configured.

## Redis and jobs

Install the `redis` extra and set `APP_REDIS__DSN`. `JsonCache` then caches single todos (`APP_REDIS__CACHE_TTL`, default 60 s) and is best-effort: a Redis failure is logged and read as a miss, and writes are skipped. `/ready` reports `redis`. Pool and timeouts: `APP_REDIS__MAX_CONNECTIONS`, `SOCKET_TIMEOUT`, `SOCKET_CONNECT_TIMEOUT`.

Setting any `APP_JOBS__` variable (it requires `APP_REDIS__DSN`) replaces `InlineJobs` with `RedisJobs` and a Taskiq broker. `APP_JOBS__TRANSPORT` selects Redis streams (default) or RabbitMQ (`rabbitmq` extra, `APP_JOBS__RABBITMQ_URL`); job state and results always live in Redis for `APP_JOBS__TTL` seconds, and `APP_JOBS__QUEUE_NAME` names the stream or queue. Run the worker with `uv run taskiq worker app.bootstrap.jobs:broker --workers 1` (the `jobs` Compose profile does this in containers). The API connects to the broker lazily on the first submission; `/ready` reports `jobs` as `ok` once it can. A job whose submission is not confirmed returns 503 and may be retried with the same ID.

## Events

Setting any `APP_EVENTS__` variable (it requires `APP_POSTGRES__DSN`) makes `SQLTodoUnitOfWork` stage every todo event as an `outbox` row in the transaction of the change, with the `TodoEventData` contract (`schema_version` 1) as payload and the request's trace context. The API never connects to the broker, so a broker outage does not affect writes or `/ready`. The relay worker (`python -m app.bootstrap.workers relay`) leases due rows with `FOR UPDATE SKIP LOCKED`, publishes them to `APP_EVENTS__DESTINATION` and records the result: delivered, retried with exponential backoff (up to 300 s), or failed after `APP_EVENTS__PUBLISH_ATTEMPTS`. `APP_EVENTS__TRANSPORT` selects Kafka (`kafka` extra; `acks=all`, keyed by todo ID, consumer group `<APP_EVENTS__CONSUMER_GROUP_PREFIX>.<consumer>`) or RabbitMQ (`rabbitmq` extra, `APP_EVENTS__RABBITMQ_URL`; a durable queue, persistent, mandatory, confirmed publications). The RabbitMQ transport delivers each event to one queue, so it carries one consumer kind; Kafka gives every consumer group its own copy.

Consumers run as `python -m app.bootstrap.workers <name>` (registry `CONSUMERS`). They acknowledge an event after it was applied, retry while a dependency is unavailable (`APP_EVENTS__DELIVERY_ATTEMPTS`, backoff from 1 s), keep events that cannot be applied in `event_quarantine`, and release in-flight messages on shutdown. `retry-event UUID` makes a failed outbox row pending again. See the [operations runbook](operations.md).

## MongoDB history

Install the `mongodb` extra and set `APP_MONGODB__DSN` (with events configured). The `history` consumer projects todo events into the `todo_history` collection of `APP_MONGODB__DATABASE` with unique indexes on the event ID and on todo ID plus version, so a replayed event is a no-op and a different event for the same slot is quarantined as a conflict. `GET /api/v1/todos/{id}/history` (scope `todos:read`) lists the events newest first and is registered only in this configuration; `/ready` reports `mongodb`. The projection lags behind writes by the relay and consumer delay.

## GraphQL

Install the `graphql` extra (`uv sync --extra graphql`) and set `APP_GRAPHQL__ENABLED=true`. `create_app()` then imports the Strawberry modules and mounts `POST /graphql`; without the setting the route returns 404 and Strawberry is never imported. Queries `todo` and `todos` need `todos:read`, mutations `createTodo` (idempotent by ID) and `completeTodo(expectedVersion)` need `todos:write`, and `todoHistory` exists only when the history is wired. The bearer token goes through the same `Authenticator` as REST (so JWT, `APP_AUTH__DISABLED` and fail-closed behave identically). Errors carry `extensions.code` from the REST error table; unexpected failures return the message "Internal server error" and are logged. `APP_GRAPHQL__MAX_DEPTH` (10) limits nesting; queries over `GET`, batching and subscriptions are off; GraphiQL is served at `GET /graphql` only while `APP_DOCS_ENABLED` resolves to true (off in production).

## CLI

Install the `cli` extra and run `uv run hex-app todos ...` (see the README for the commands and exit codes). Each command creates a container from `make_container(settings)` without `api_providers()`, runs one use case in a request scope and closes the container. It authenticates nobody and checks no scope, so treat it like a database shell. `history` is registered only when the history is wired. Workers are not part of this CLI: `python -m app.bootstrap.workers` and `taskiq worker` keep their entrypoints because they are long-running processes with signal handling, a metrics server and a readiness file.

The base install needs no extra. A component's drivers are imported only by its adapter and provider, so importing `app` or `app.bootstrap.http` loads none of them; `tests/test_package.py` checks this.

## Enable or remove a component

Every component is enabled by its extra plus its settings section and works without touching code. To drop one for good, remove it in a fresh copy, before the first production migration: delete its files, unwire it as shown, drop its extra with `uv remove` (or edit `[project.optional-dependencies]` and run `uv lock`), and remove its settings section, `.env.example` block, Compose services and README and docs mentions. Then run `uv run poe check`. Layer contracts that name a deleted module in `pyproject.toml`, and its forbidden-import entries, shrink with it.

| Component | Enable | Delete | Unwire | Extra | Settings | Compose |
| --- | --- | --- | --- | --- | --- | --- |
| PostgreSQL | `APP_POSTGRES__DSN`, `poe migrate` | `adapters/outbound/sql/`, `bootstrap/postgres.py`, `migrations/`, `alembic.ini`, `tests/integration/` and the SQL contract runs | `PostgresProvider` branch in `make_container()`; the `poe migrate` and `test-live` tasks; the production-requires-PostgreSQL validator in `Settings`. Events, history and the outbox need PostgreSQL, so remove them first | `postgres` | `APP_POSTGRES__*` | `postgres` (dev), `migrate` |
| Events and outbox | any `APP_EVENTS__*` variable, a transport extra | `adapters/outbound/sql/outbox.py`, `adapters/inbound/events/consumer.py`, `bootstrap/events.py`, `bootstrap/workers.py`, `adapters/messaging/transport.py`, the `OutboxRow` and `QuarantineRow` tables (add a revision that drops them) | `stage_events` in `bootstrap/postgres.py`; `add_event` calls that stage outbox rows; the `workers` docs and Compose services | `kafka` or `rabbitmq` | `APP_EVENTS__*` | `relay` |
| Kafka transport | `APP_EVENTS__TRANSPORT=kafka` | `adapters/messaging/kafka.py` | its branch in the transport factory in `bootstrap/events.py`; the `kafka_bootstrap_servers` setting | `kafka` | `APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS` | `kafka` (dev) |
| RabbitMQ transport | `APP_EVENTS__TRANSPORT=rabbitmq` (events) or `APP_JOBS__TRANSPORT=rabbitmq` (jobs) | `adapters/messaging/rabbit.py`; for jobs the RabbitMQ branch of `adapters/outbound/taskiq.py` | its branch in the transport factory; `rabbitmq_url` settings | `rabbitmq` | `APP_EVENTS__RABBITMQ_URL`, `APP_JOBS__RABBITMQ_URL` | `rabbitmq` (dev) |
| Taskiq jobs | any `APP_JOBS__*` variable, `APP_REDIS__DSN` | `adapters/outbound/redis/jobs.py`, `adapters/outbound/taskiq.py`, `bootstrap/taskiq.py`, `bootstrap/jobs.py` | `JobsProvider` branch in `make_container()`; the summary routes and `RequestSummary`, `GetSummary` and `BuildSummary` if nothing else needs jobs (keep `InlineJobs` otherwise) | `redis` (and `rabbitmq`) | `APP_JOBS__*` | `jobs` |
| Redis cache | `APP_REDIS__DSN` | `adapters/outbound/redis/cache.py`, `bootstrap/redis.py` | `RedisProvider` branch in `make_container()`; the `TodoCache` port and its use cases if no cache is wanted. Keep the Redis client while jobs use Redis | `redis` | `APP_REDIS__*` | `redis` (dev) |
| MongoDB history | `APP_MONGODB__DSN` with events | `adapters/outbound/mongo/`, `adapters/inbound/events/todos.py`, `adapters/inbound/http/todos/history.py`, `bootstrap/mongodb.py`, `tests/contracts/todo_history.py` | `MongoProvider` branch and `history_enabled()` in `ioc.py` and `http.py`; the `history` entry of `CONSUMERS`; `todoHistory` in GraphQL; the `history` CLI command | `mongodb` | `APP_MONGODB__*` | `history`, `mongodb` (dev) |
| JWT | `APP_AUTH__ISSUER`, `JWKS_URL`, `AUDIENCE` | `adapters/inbound/http/jwt_verifier.py`, `bootstrap/auth.py`, `tests/adapters/inbound/http/jwks.py` | `api_providers()` in `ioc.py` and its call in `http.py`; the `jwt_configured` rules in `AuthSettings`. Replace `RejectingAuthenticator` with your own `Authenticator` | `jwt` | `APP_AUTH__*` | none |
| Keycloak dev profile | `--profile keycloak` | `deploy/keycloak/`, `tests/integration/test_keycloak.py` | the `keycloak` service in `compose.dev.yml` and the `full` profile entry | none | none | `keycloak` (dev) |
| GraphQL | `APP_GRAPHQL__ENABLED=true` | `adapters/inbound/http/graphql.py`, `adapters/inbound/http/todos/graphql.py`, `tests/adapters/inbound/http/test_graphql.py` | `graphql_router()` and the `graphql.enabled` branch in `bootstrap/http.py`; `GraphQLSettings` | `graphql` | `APP_GRAPHQL__*` | none |
| CLI | `uv run hex-app` | `adapters/inbound/cli/`, `bootstrap/cli.py`, `tests/adapters/inbound/cli/`, `tests/bootstrap/test_cli.py` | `[project.scripts]` in `pyproject.toml` | `cli` | none | none |

Files are relative to `src/app/` unless they start with `tests/`, `migrations/` or `deploy/`. A component that is only disabled costs nothing: its modules are not imported, `/ready` has no check for it, and the base install passes `/live` and `/ready` without credentials.
