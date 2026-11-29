from uuid import UUID

from app.domain.todos.model import Todo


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
