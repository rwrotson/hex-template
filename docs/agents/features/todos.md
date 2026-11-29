# Todos feature

The example feature; it shows every layer and is meant to be replaced.

| Layer | Module |
| --- | --- |
| Domain | `src/app/domain/todos/model.py`: `Todo` (`create`, `complete`, `matches`), `TodoStatus`, `TodoEvent` |
| Application | `src/app/application/todos/ports.py` (`TodoRepository`, `TodoUnitOfWork`, `TodoCache`, `TodoSummaryJobs`, `TodoHistory`), `use_cases.py` (`CreateTodo`, `CompleteTodo`, `GetTodo`, `ListTodos`, `GetHistory`, `RecordHistory`, `BuildSummary`, `RequestSummary`, `GetSummary`, feature errors) |
| Outbound | `src/app/adapters/outbound/memory/todos.py`, `src/app/adapters/outbound/sql/todos.py` (`TodoRow`, `SQLTodoRepository`, `SQLTodoUnitOfWork`; migration `0002_todos`); cache and jobs use the generic `NullCache` and `InlineJobs`, or `JsonCache` and `RedisJobs` in `adapters/outbound/redis/` with Taskiq (see the [jobs guide](jobs.md)) |
| Inbound | `src/app/adapters/inbound/http/todos/rest.py` (`/api/v1/todos`), `summaries.py` (`/api/v1/todo-summaries`), `history.py` (`/api/v1/todos/{id}/history`, only with MongoDB and events); `src/app/adapters/inbound/events/todos.py` (history handler) |
| Wire and history | `src/app/adapters/wire/todos.py` (`TodoEventData`), `src/app/adapters/outbound/mongo/todos_history.py` (`MongoTodoHistory`); see the [events guide](events.md) |
| Bootstrap | `MemoryTodosProvider`, `TodosProvider` in `src/app/bootstrap/ioc.py`, `PostgresProvider` in `src/app/bootstrap/postgres.py`, `RedisProvider` in `redis.py`, `JobsProvider` in `taskiq.py`; routers in `src/app/bootstrap/http.py` |

- Creation is idempotent by the client-chosen UUID: same content returns the stored todo (200), other content raises `TodoIdConflictError` (409).
- Completion takes `expected_version`; the use case checks it, and `replace()` checks it again when staging. Every change stages a `TodoEvent` in the same unit of work and invalidates the cache after commit.
- Scopes: `todos:read` (list, get, history), `todos:write` (create, complete), `jobs:manage` (summaries). Summary jobs belong to the principal's subject. The scope names are granted by the identity provider (`deploy/keycloak/realm.json` in development) as the `scope` claim; keep the realm, README scope table and routers in step when a scope changes.
- `tests/contracts/todo_unit_of_work.py` defines the unit-of-work contract (commit visibility, rollback, duplicate insert, versioned replace, ordering, counts); `tests/adapters/outbound/memory/test_todos.py` runs it against the in-memory adapter and `tests/integration/test_sql_todos.py` against PostgreSQL (live only). Every new `TodoUnitOfWork` implementation runs it too.
- Tests per layer: `tests/domain/test_todos.py`, `tests/application/test_todos.py`, `tests/adapters/inbound/http/test_todos.py`.
