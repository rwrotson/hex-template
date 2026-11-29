from collections.abc import Sequence
from typing import override
from uuid import UUID

from app.application.errors import ConflictError
from app.application.todos.ports import TodoHistory
from app.domain.todos.model import Todo, TodoEvent


class RecordingCache:
    """Dictionary-backed todo cache that records invalidations."""

    def __init__(self) -> None:
        self.values: dict[UUID, Todo] = {}
        self.invalidated: list[UUID] = []

    async def get(self, key: UUID) -> Todo | None:
        """Return a cached todo."""
        return self.values.get(key)

    async def put(self, value: Todo) -> None:
        """Cache a todo."""
        self.values[value.id] = value

    async def invalidate(self, key: UUID) -> None:
        """Drop a todo and record the key."""
        self.values.pop(key, None)
        self.invalidated.append(key)


class MemoryHistory(TodoHistory):
    """In-process todo history with the projection's idempotency rules."""

    def __init__(self) -> None:
        self.events: list[TodoEvent] = []

    @override
    async def add(self, event: TodoEvent) -> None:
        """Record an event unless an identical one exists; reject a different one."""
        for existing in self.events:
            same_slot = (existing.todo_id, existing.version) == (event.todo_id, event.version)
            if existing.event_id == event.event_id or same_slot:
                if existing != event:
                    raise ConflictError(f"Another event exists for todo {event.todo_id}")
                return
        self.events.append(event)

    @override
    async def page(self, todo_id: UUID, offset: int, limit: int) -> Sequence[TodoEvent]:
        """Return the events of one todo, newest version first."""
        events = sorted(
            (event for event in self.events if event.todo_id == todo_id),
            key=lambda event: event.version,
            reverse=True,
        )
        return events[offset : offset + limit]
