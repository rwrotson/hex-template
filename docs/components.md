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
| Redis cache and Taskiq jobs | `NullCache`, `InlineJobs` | Planned |
| Transactional outbox, event relay and consumers (Kafka, RabbitMQ), MongoDB history projection | Event staging in memory | Planned |
| JWT verification against a JWKS endpoint | `RejectingAuthenticator` | Planned |
| GraphQL and CLI inbound adapters | — | Planned |

## PostgreSQL

Install the `postgres` extra (`uv sync --extra postgres`) and set `APP_POSTGRES__DSN=postgresql+psycopg://user:password@host:5432/db`. `SQLTodoUnitOfWork` then replaces the in-memory unit of work: todos persist, creation stays idempotent by ID (`ON CONFLICT DO NOTHING`), and completion is a versioned `UPDATE`. The engine is created at startup without connecting; the pool is configured with `APP_POSTGRES__POOL_SIZE`, `MAX_OVERFLOW`, `POOL_TIMEOUT` and `CONNECT_TIMEOUT`.

Apply the schema before starting the application: `uv run poe migrate` (Alembic, `migrations/`), or the `migrate` Compose service in deployment. Revision `0001_platform` creates the `outbox` and `event_quarantine` tables used by the events component, `0002_todos` the `todos` table. `/ready` reports `postgres` as `ok` only when `alembic_version` is readable, so an unmigrated or unreachable database returns 503 from `/ready` while `/live` and process startup are unaffected. `APP_ENVIRONMENT=production` requires the PostgreSQL settings. Outbox rows are not written yet: they are staged only when the events component is configured.

The base install needs no extra. A component's drivers are imported only by its adapter and provider, so importing `app` or `app.bootstrap.http` loads none of them; `tests/test_package.py` checks this.
