from collections.abc import AsyncIterator

from dishka import Provider, Scope, provide
from pymongo import AsyncMongoClient

from app.adapters.outbound.mongo.todos_history import Document, MongoTodoHistory
from app.application.todos.ports import TodoHistory
from app.application.todos.use_cases import GetHistory, RecordHistory
from app.bootstrap.readiness import DependencyCheck
from app.config import MongoDBSettings, Settings

type MongoClient = AsyncMongoClient[Document]


def mongodb_settings(settings: Settings) -> MongoDBSettings:
    """Return the mongodb section, which this provider is only installed with."""
    if settings.mongodb is None:
        raise RuntimeError("MongoProvider requires APP_MONGODB__DSN")
    return settings.mongodb


class MongoProvider(Provider):
    """MongoDB client, the todo history projection and its use cases."""

    @provide(scope=Scope.APP)
    async def client(self, settings: Settings) -> AsyncIterator[MongoClient]:
        """Create the pooled client; no connection opens until the first operation."""
        mongodb = mongodb_settings(settings)
        client: MongoClient = AsyncMongoClient(
            mongodb.dsn.get_secret_value(),
            tz_aware=True,
            uuidRepresentation="standard",
            maxPoolSize=mongodb.max_pool_size,
            serverSelectionTimeoutMS=int(mongodb.server_selection_timeout * 1000),
            connect=False,
        )
        yield client
        await client.close()

    @provide(scope=Scope.APP)
    async def todo_history(self, client: MongoClient, settings: Settings) -> TodoHistory:
        """Open the history collection and ensure its indexes; an outage fails this resolution."""
        return await MongoTodoHistory.create(client[mongodb_settings(settings).database])

    get_history = provide(GetHistory, scope=Scope.REQUEST)
    record_history = provide(RecordHistory, scope=Scope.REQUEST)

    @provide(scope=Scope.APP)
    def mongodb_check(self, client: MongoClient) -> DependencyCheck:
        """Ping MongoDB."""

        async def probe() -> None:
            await client.admin.command("ping")

        return DependencyCheck("mongodb", probe)
