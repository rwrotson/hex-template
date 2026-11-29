from collections import Counter
from types import TracebackType
from typing import Self, final, override
from uuid import UUID

from app.application.todos.ports import TodoRepository, TodoUnitOfWork
from app.domain.todos.model import Todo, TodoEvent, TodoStatus


@final
class MemoryTodoStore:
    """Committed todos and events shared by the units of work of one container."""

    def __init__(self) -> None:
        self.todos: dict[UUID, Todo] = {}
        self.events: list[TodoEvent] = []


@final
class MemoryTodoRepository(TodoRepository):
    """Stage todo changes over a store until the unit of work commits."""

    def __init__(self, store: MemoryTodoStore) -> None:
        self._store = store
        self.pending: dict[UUID, Todo] = {}

    def _visible(self) -> dict[UUID, Todo]:
        return {**self._store.todos, **self.pending}

    @override
    async def get(self, todo_id: UUID) -> Todo | None:
        """Find a staged or committed todo."""
        return self._visible().get(todo_id)

    @override
    async def insert(self, todo: Todo) -> bool:
        """Stage a new todo unless its ID exists."""
        if todo.id in self._visible():
            return False
        self.pending[todo.id] = todo
        return True

    @override
    async def replace(self, todo: Todo, expected_version: int) -> bool:
        """Stage a new version if the visible one is at `expected_version`."""
        current = self._visible().get(todo.id)
        if current is None or current.version != expected_version:
            return False
        self.pending[todo.id] = todo
        return True

    @override
    async def page(self, status: TodoStatus | None, offset: int, limit: int) -> list[Todo]:
        """Return visible todos in creation order."""
        todos = sorted(self._visible().values(), key=lambda todo: (todo.created_at, todo.id))
        matching = [todo for todo in todos if status is None or todo.status is status]
        return matching[offset : offset + limit]

    @override
    async def counts(self) -> dict[TodoStatus, int]:
        """Count visible todos by status."""
        return dict(Counter(todo.status for todo in self._visible().values()))


@final
class MemoryTodoUnitOfWork(TodoUnitOfWork):
    """In-process unit of work; changes and events reach the store only on commit."""

    def __init__(self, store: MemoryTodoStore) -> None:
        self._store = store
        self._todos = MemoryTodoRepository(store)
        self._events: list[TodoEvent] = []

    @property
    @override
    def todos(self) -> MemoryTodoRepository:
        """Expose the repository bound to this unit of work."""
        return self._todos

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Discard uncommitted changes."""
        self._todos.pending.clear()
        self._events.clear()

    @override
    async def add_event(self, event: TodoEvent) -> None:
        """Stage an event until commit."""
        self._events.append(event)

    @override
    async def commit(self) -> None:
        """Publish staged todos and events to the store."""
        self._store.todos.update(self._todos.pending)
        self._store.events.extend(self._events)
        self._todos.pending.clear()
        self._events.clear()
