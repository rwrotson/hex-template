import pytest
from pydantic import SecretStr

from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.outbound.mongo.todos_history import MongoTodoHistory
from app.application.todos.ports import TodoHistory
from app.application.todos.use_cases import GetHistory, RecordHistory
from app.bootstrap.ioc import history_enabled, make_container
from app.bootstrap.mongodb import MongoClient, mongodb_settings
from app.config import EventsSettings, MongoDBSettings, PostgresSettings, Settings
from tests.bootstrap.fakes import (
    FakeEngine,
    FakeMongoClient,
    with_engine,
    with_memory_todos,
    with_mongo,
)

DSN = "postgresql+psycopg://app:secret@127.0.0.1:1/app"


def configured() -> Settings:
    """Settings that enable the history without reachable servers."""
    return Settings(
        environment="test",
        readiness_cache_ttl=0,
        postgres=PostgresSettings(dsn=SecretStr(DSN)),
        events=EventsSettings(),
        mongodb=MongoDBSettings(dsn=SecretStr("mongodb://127.0.0.1:1"), database="history"),
    )


async def test_history_components_are_installed_with_mongodb() -> None:
    client = FakeMongoClient()
    container = make_container(
        configured(),
        with_engine(FakeEngine()),
        with_mongo(client),
        with_memory_todos(),
    )

    history = await container.get(TodoHistory)
    async with container() as request:
        await request.get(GetHistory)
        await request.get(RecordHistory)
    status = await (await container.get(ReadinessProbe)).status()

    assert isinstance(history, MongoTodoHistory)
    assert len(client.collection.indexes) == 2
    assert status == {"postgres": "ok", "mongodb": "ok"}
    assert client.admin.commands == ["ping"]
    await container.close()


async def test_the_client_is_created_without_connecting_and_closed() -> None:
    container = make_container(configured())

    client = await container.get(MongoClient)

    assert client.options.pool_options.max_pool_size == 100
    await container.close()


def test_history_needs_mongodb_and_events() -> None:
    assert history_enabled(configured())
    assert not history_enabled(Settings(environment="test"))


def test_provider_requires_the_mongodb_section() -> None:
    with pytest.raises(RuntimeError, match="APP_MONGODB__DSN"):
        mongodb_settings(Settings(environment="test"))
