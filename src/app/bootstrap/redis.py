from collections.abc import AsyncIterator

from dishka import Provider, Scope, provide
from redis.asyncio import Redis

from app.adapters.outbound.redis.cache import JsonCache
from app.application.todos.ports import TodoCache
from app.bootstrap.readiness import DependencyCheck
from app.config import RedisSettings, Settings
from app.domain.todos.model import Todo

TODO_CACHE_PREFIX = "app:cache:todo"


def redis_settings(settings: Settings) -> RedisSettings:
    """Return the redis section, which this provider is only installed with."""
    if settings.redis is None:
        raise RuntimeError("RedisProvider requires APP_REDIS__DSN")
    return settings.redis


class RedisProvider(Provider):
    """Redis client, todo cache and readiness check; replaces the null cache."""

    @provide(scope=Scope.APP)
    async def client(self, settings: Settings) -> AsyncIterator[Redis]:
        """Create the pooled client; no connection opens until the first command."""
        redis = redis_settings(settings)
        client = Redis.from_url(
            redis.dsn.get_secret_value(),
            decode_responses=True,
            max_connections=redis.max_connections,
            socket_timeout=redis.socket_timeout,
            socket_connect_timeout=redis.socket_connect_timeout,
        )
        yield client
        await client.aclose()

    @provide(scope=Scope.APP)
    def todo_cache(self, client: Redis, settings: Settings) -> TodoCache:
        """Cache todos in Redis; failures degrade to cache misses."""
        return JsonCache(
            client,
            TODO_CACHE_PREFIX,
            Todo,
            key_of=lambda todo: todo.id,
            ttl=redis_settings(settings).cache_ttl,
        )

    @provide(scope=Scope.APP)
    def redis_check(self, client: Redis) -> DependencyCheck:
        """Ping Redis."""

        async def probe() -> None:
            await client.ping()

        return DependencyCheck("redis", probe)
