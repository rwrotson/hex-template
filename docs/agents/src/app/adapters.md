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
- A component adapter (database, cache, broker) gets its own package, imports its driver only there, and belongs to an extra. Client creation must not require a reachable server; an outage affects `/ready` only. Add its readiness check in `app.bootstrap`.
- Behavior shared by every implementation of a port belongs in `tests/contracts/`; run it against each adapter.
