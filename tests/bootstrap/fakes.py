from typing import cast

from dishka import Provider, Scope, provide
from redis.asyncio import Redis

from tests.adapters.outbound.redis.fakes import FakeRedis


def with_redis(fake: FakeRedis) -> Provider:
    """Provide a fake Redis client in place of the real one."""

    class FakeRedisProvider(Provider):
        @provide(scope=Scope.APP)
        def redis(self) -> Redis:
            return cast("Redis", fake)

    return FakeRedisProvider()
