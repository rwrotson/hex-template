from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from app.application.ports import Cache, Jobs, UnitOfWork
from app.domain.todos.model import Todo, TodoEvent, TodoStatus


class TodoRepository(Protocol):
    """Read and stage todos within a unit of work."""

    async def get(self, todo_id: UUID) -> Todo | None:
        """Find a todo, including changes staged in the current unit of work."""
        ...

    async def insert(self, todo: Todo) -> bool:
        """Stage a new todo; return `False` when its ID already exists."""
        ...

    async def replace(self, todo: Todo, expected_version: int) -> bool:
        """Stage a new version; return `False` when the stored version differs."""
        ...

    async def page(self, status: TodoStatus | None, offset: int, limit: int) -> Sequence[Todo]:
        """Return todos in creation order, optionally filtered by status."""
        ...

    async def counts(self) -> Mapping[TodoStatus, int]:
        """Count todos by status; absent statuses may be omitted."""
        ...


class TodoUnitOfWork(UnitOfWork, Protocol):
    """A transaction over todos and the events describing their changes."""

    @property
    def todos(self) -> TodoRepository:
        """Expose the repository bound to this transaction."""
        ...

    async def add_event(self, event: TodoEvent) -> None:
        """Record an event that is committed with the todo change."""
        ...


class TodoCache(Cache[UUID, Todo], Protocol):
    """Cache of single todos by ID."""


class TodoSummaryJobs(Jobs, Protocol):
    """Jobs that count todos by status."""


class TodoHistory(Protocol):
    """Projection of todo events; recording an identical event again is a no-op."""

    async def add(self, event: TodoEvent) -> None:
        """Record an event; raise `ConflictError` if its ID or todo version holds another event."""
        ...

    async def page(self, todo_id: UUID, offset: int, limit: int) -> Sequence[TodoEvent]:
        """Return the events of one todo, newest version first."""
        ...
