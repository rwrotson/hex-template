# Domain

- `src/app/domain/` holds entities, value rules and domain events. It imports only the standard library; import-linter and `tests/test_architecture.py` enforce it.
- `errors.py` defines `DomainError` and its kinds `InvalidInputError` (422) and `InvalidStateError` (409). Raise them from constructors and state transitions; do not add HTTP or persistence concepts.
- Entities are `@final` frozen slots dataclasses; state changes return a new instance (`dataclasses.replace`) and bump `version` when the entity uses optimistic concurrency.
- Pass time in (`now: datetime`); the domain never reads the clock or generates IDs for entities. Event IDs may use `uuid4()`.
- Each feature has its own package (`domain/todos/`); see the [todos feature guide](../../features/todos.md).
- Test domain rules directly in `tests/domain/`, without adapters.
