# Application

- `src/app/application/` holds use cases, ports and application errors. It imports only the domain and the standard library: no FastAPI, Pydantic, dishka, settings, logging or drivers.
- `errors.py`: `ApplicationError` with the kinds `NotFoundError` (404), `ConflictError` (409) and `DependencyUnavailableError` (503). Define feature errors as `@final` subclasses next to the use cases (`TodoNotFoundError`). A new kind needs a row in `ERRORS` in `src/app/adapters/inbound/http/errors.py` (GraphQL reuses it), in the CLI table in `src/app/adapters/inbound/cli/runtime.py` and in `docs/architecture.md`.
- `ports.py`: platform ports shared by features: `UnitOfWork`, `Jobs` and `Job`, `Cache[K, V]`, and the `JsonValue` type. Feature ports live in `application/<feature>/ports.py` and extend them (`TodoUnitOfWork(UnitOfWork, Protocol)`).
- Ports are `Protocol` classes expressed in domain terms, without driver types. Give a feature-specific port its own type (`TodoSummaryJobs(Jobs, Protocol)`) so the container can provide it separately.
- Todo history: the `TodoHistory` port (`add`, `page` newest first), `GetHistory` (checks the todo exists, pages `limit + 1`) and `RecordHistory` (called by the event consumer). `check_page()` validates offsets and limits for list use cases.
- Use cases are `@final` frozen slots dataclasses whose fields are ports, called with `__call__`. dishka builds them from their fields, so a new dependency only needs a provider.
- A use case owns its transaction: it enters the unit of work, stages changes and events, and commits. Do not commit inside repository methods.
- List use cases fetch `limit + 1` items; the HTTP adapter turns the extra item into `has_more`.
- Test use cases in `tests/application/` with the in-memory adapters and fakes from `tests/fakes.py`, without FastAPI.
