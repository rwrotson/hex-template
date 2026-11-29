from typing import final, override

from app.application.ports import Cache


@final
class NullCache[K, V](Cache[K, V]):
    """Cache that stores nothing, so every read goes to the source of truth."""

    @override
    async def get(self, key: K) -> V | None:
        """Report a cache miss."""
        return None

    @override
    async def put(self, value: V) -> None:
        """Ignore the value."""

    @override
    async def invalidate(self, key: K) -> None:
        """Ignore the invalidation."""
