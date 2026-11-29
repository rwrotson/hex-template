from collections.abc import Callable
from typing import final, override

import structlog
from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.application.ports import Cache

logger = structlog.get_logger()


@final
class JsonCache[K, V](Cache[K, V]):
    """Best-effort read cache of JSON values; Redis failures are logged and read as a miss."""

    def __init__(
        self,
        redis: Redis,
        prefix: str,
        kind: type[V],
        key_of: Callable[[V], K],
        ttl: int,
    ) -> None:
        self._redis = redis
        self._prefix = prefix
        self._adapter = TypeAdapter(kind)
        self._key_of = key_of
        self._ttl = ttl

    def key(self, key: K) -> str:
        """Return the Redis key of a cache key."""
        return f"{self._prefix}:{key}"

    @override
    async def get(self, key: K) -> V | None:
        """Return the cached value; a failure or a corrupt entry is a miss."""
        try:
            payload = await self._redis.get(self.key(key))
            return None if payload is None else self._adapter.validate_json(payload)
        except (RedisError, ValidationError) as error:
            logger.warning("cache_read_failed", key=self.key(key), error=type(error).__name__)
            return None

    @override
    async def put(self, value: V) -> None:
        """Store the value with the configured TTL."""
        key = self.key(self._key_of(value))
        try:
            await self._redis.set(key, self._adapter.dump_json(value), ex=self._ttl)
        except RedisError as error:
            logger.warning("cache_write_failed", key=key, error=type(error).__name__)

    @override
    async def invalidate(self, key: K) -> None:
        """Delete the cached value."""
        try:
            await self._redis.delete(self.key(key))
        except RedisError as error:
            logger.warning(
                "cache_invalidation_failed", key=self.key(key), error=type(error).__name__
            )
