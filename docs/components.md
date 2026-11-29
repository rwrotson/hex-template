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
| PostgreSQL unit of work and migrations | `MemoryTodoUnitOfWork` | Planned |
| Redis cache and Taskiq jobs | `NullCache`, `InlineJobs` | Planned |
| Transactional outbox, event relay and consumers (Kafka, RabbitMQ), MongoDB history projection | Event staging in memory | Planned |
| JWT verification against a JWKS endpoint | `RejectingAuthenticator` | Planned |
| GraphQL and CLI inbound adapters | — | Planned |

The base install has no optional extras. A component's drivers are imported only by its adapter and provider, so importing `app` or `app.bootstrap.http` loads none of them; `tests/test_package.py` checks this.
