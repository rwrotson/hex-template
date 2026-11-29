import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import cast

from dishka import Provider, Scope, provide
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.messaging.transport import DeliveryHandler, Transport
from app.adapters.outbound.memory.todos import MemoryTodoUnitOfWork
from app.application.todos.ports import TodoUnitOfWork
from app.bootstrap.mongodb import MongoClient
from tests.adapters.outbound.mongo.fakes import FakeCollection, FakeDatabase
from tests.adapters.outbound.redis.fakes import FakeRedis


def with_redis(fake: FakeRedis) -> Provider:
    """Provide a fake Redis client in place of the real one."""

    class FakeRedisProvider(Provider):
        @provide(scope=Scope.APP)
        def redis(self) -> Redis:
            return cast("Redis", fake)

    return FakeRedisProvider()


class FakeConnection:
    """Connection that records executed statements."""

    def __init__(self, statements: list[str], error: Exception | None) -> None:
        self._statements = statements
        self._error = error

    async def execute(self, statement: object) -> None:
        """Record a statement or fail like an unmigrated database."""
        if self._error is not None:
            raise self._error
        self._statements.append(str(statement))


class FakeEngine:
    """Engine whose connections record statements."""

    def __init__(self, error: Exception | None = None) -> None:
        self.statements: list[str] = []
        self._error = error

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[FakeConnection]:
        """Open a fake connection."""
        yield FakeConnection(self.statements, self._error)


def with_engine(engine: FakeEngine) -> Provider:
    """Provide a fake engine in place of the real one."""

    class FakeEngineProvider(Provider):
        @provide(scope=Scope.APP)
        def engine(self) -> AsyncEngine:
            return cast("AsyncEngine", engine)

    return FakeEngineProvider()


class FakeTransport:
    """Transport double that records its lifecycle and the subscribed handlers."""

    def __init__(self, start_failures: int = 0) -> None:
        self.calls: list[str] = []
        self.handlers: dict[str, DeliveryHandler] = {}
        self.pings = 0
        self.pinged = asyncio.Event()
        self.healthy = True
        self._start_failures = start_failures

    async def start(self) -> None:
        """Record a start or fail like an unreachable broker."""
        self.calls.append("start")
        if self._start_failures:
            self._start_failures -= 1
            raise ConnectionError("broker down")

    async def stop(self) -> None:
        """Record a stop."""
        self.calls.append("stop")

    async def ping(self) -> None:
        """Count pings; the second one signals that the worker reported its state."""
        self.pings += 1
        if self.pings >= 2:
            self.pinged.set()
        if not self.healthy:
            raise ConnectionError("broker down")

    async def publish(
        self,
        payload: bytes,
        *,
        key: str,
        message_id: str,
        headers: Mapping[str, str],
    ) -> None:
        """Accept a publication."""

    def subscribe(self, group: str, handler: DeliveryHandler) -> None:
        """Record a subscription."""
        self.handlers[group] = handler


def with_transport(transport: FakeTransport) -> Provider:
    """Provide a fake transport in place of the configured broker."""

    class FakeTransportProvider(Provider):
        @provide(scope=Scope.APP)
        def transport(self) -> Transport:
            return cast("Transport", transport)

    return FakeTransportProvider()


class FakeMongoAdmin:
    """Admin database that answers pings."""

    def __init__(self) -> None:
        self.commands: list[str] = []

    async def command(self, name: str) -> dict[str, object]:
        """Record a command."""
        self.commands.append(name)
        return {"ok": 1}


class FakeMongoClient:
    """Mongo client whose databases are one fake collection."""

    def __init__(self) -> None:
        self.admin = FakeMongoAdmin()
        self.collection = FakeCollection()

    def __getitem__(self, name: str) -> FakeDatabase:
        """Return a fake database."""
        return FakeDatabase(self.collection)


def with_mongo(client: FakeMongoClient) -> Provider:
    """Provide a fake Mongo client in place of the real one."""

    class FakeMongoProvider(Provider):
        @provide(scope=Scope.APP)
        def client(self) -> MongoClient:
            return cast("MongoClient", client)

    return FakeMongoProvider()


def with_memory_todos() -> Provider:
    """Keep todos in memory even when PostgreSQL is configured."""

    class MemoryTodosOverride(Provider):
        unit_of_work = provide(
            MemoryTodoUnitOfWork,
            scope=Scope.REQUEST,
            provides=TodoUnitOfWork,
        )

    return MemoryTodosOverride()
