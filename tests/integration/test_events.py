import asyncio
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Final, Literal, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import AsyncMongoClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.adapters.outbound.mongo.todos_history import Document
from app.application.todos.use_cases import CompleteTodo, CreateTodo, GetHistory
from app.bootstrap import workers
from app.bootstrap.events import make_transport
from app.bootstrap.http import create_app
from app.bootstrap.ioc import make_container
from app.config import AuthSettings, EventsSettings, MongoDBSettings, PostgresSettings, Settings

KAFKA: Final[str | None] = os.environ.get("APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS")
RABBITMQ: Final[str | None] = os.environ.get("APP_EVENTS__RABBITMQ_URL")
MONGODB: Final[str | None] = os.environ.get("APP_MONGODB__DSN")
TIMEOUT_SECONDS: Final[float] = 30.0

type Transport = Literal["kafka", "rabbitmq"]

pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.skipif(MONGODB is None, reason="APP_MONGODB__DSN is not set; events feed MongoDB"),
]

TRANSPORTS: Final = [
    pytest.param(
        "kafka",
        marks=pytest.mark.skipif(
            KAFKA is None, reason="APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS is not set"
        ),
    ),
    pytest.param(
        "rabbitmq",
        marks=pytest.mark.skipif(RABBITMQ is None, reason="APP_EVENTS__RABBITMQ_URL is not set"),
    ),
]


def events_settings(transport: Transport) -> EventsSettings:
    """Events on a fresh topic or queue, so runs do not see each other's messages."""
    suffix = uuid4().hex[:12]
    if transport == "kafka":
        return EventsSettings(
            transport="kafka",
            kafka_bootstrap_servers=cast("str", KAFKA),
            destination=f"test.todo-events.{suffix}",
            consumer_group_prefix=f"test.{suffix}",
        )
    return EventsSettings(
        transport="rabbitmq",
        rabbitmq_url=SecretStr(cast("str", RABBITMQ)),
        destination=f"test.todo-events.{suffix}",
    )


@pytest.fixture(params=TRANSPORTS)
async def settings(request: pytest.FixtureRequest, postgres_dsn: str) -> AsyncIterator[Settings]:
    database = f"test_{uuid4().hex}"
    settings = Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(disabled=True),
        postgres=PostgresSettings(dsn=SecretStr(postgres_dsn)),
        events=events_settings(request.param),
        mongodb=MongoDBSettings(dsn=SecretStr(cast("str", MONGODB)), database=database),
    )
    engine = create_async_engine(postgres_dsn)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE todos, outbox, event_quarantine"))
    await engine.dispose()

    yield settings

    client: AsyncMongoClient[Document] = AsyncMongoClient(cast("str", MONGODB))
    await client.drop_database(database)
    await client.close()


@pytest.fixture
async def engine(postgres_dsn: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(postgres_dsn)
    yield engine
    await engine.dispose()


async def eventually[T](probe: Callable[[], Awaitable[T]], done: Callable[[T], bool]) -> T:
    """Poll `probe` until `done` accepts its result."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    while True:
        result = await probe()
        if done(result):
            return result
        assert time.monotonic() < deadline, result
        await asyncio.sleep(0.1)


async def scalar(engine: AsyncEngine, statement: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(statement), params)).scalar_one()


async def test_outbox_events_reach_the_history_and_poison_is_quarantined(
    settings: Settings,
    engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    stop = asyncio.Event()
    relay_ready, history_ready = tmp_path / "relay", tmp_path / "history"
    tasks = [
        asyncio.create_task(
            workers.serve(settings, "relay", stop, ready_file=relay_ready, interval=0.2)
        ),
        asyncio.create_task(
            workers.serve(settings, "history", stop, ready_file=history_ready, interval=0.2),
        ),
    ]
    container = make_container(settings)

    async def workers_ready() -> bool:
        return relay_ready.exists() and history_ready.exists()

    try:
        await eventually(workers_ready, bool)
        todo_id = uuid4()
        async with container() as scope:
            await (await scope.get(CreateTodo))(todo_id, "Projected", None)
        async with container() as scope:
            await (await scope.get(CompleteTodo))(todo_id, 1)

        async def history() -> list[int]:
            async with container() as scope:
                events = await (await scope.get(GetHistory))(todo_id, 0, 10)
            return [event.version for event in events]

        assert await eventually(history, lambda versions: len(versions) == 2) == [2, 1]
        delivered = await scalar(engine, "SELECT count(*) FROM outbox WHERE state = 'delivered'")
        assert delivered == 2

        raw = f"invalid-{uuid4()}".encode()
        assert settings.events is not None
        transport = make_transport(settings.events)
        await transport.start()
        try:
            await transport.publish(raw, key="invalid", message_id=str(uuid4()), headers={})
        finally:
            await transport.stop()

        async def quarantined() -> object:
            return await scalar(
                engine,
                "SELECT count(*) FROM event_quarantine WHERE payload = :raw",
                raw=raw.decode(),
            )

        await eventually(quarantined, lambda count: count == 1)
    finally:
        stop.set()
        await asyncio.gather(*tasks)
        await container.close()

    assert not relay_ready.exists()
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        page = client.get(f"/api/v1/todos/{todo_id}/history").json()
    assert [item["type"] for item in page["items"]] == ["todo.completed", "todo.created"]


async def test_retry_event_republishes_a_failed_event(
    settings: Settings,
    engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    container = make_container(settings)
    todo_id = uuid4()
    async with container() as scope:
        await (await scope.get(CreateTodo))(todo_id, "Retried", None)
    await container.close()
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE outbox SET state = 'failed', attempts = 10"))
    event_id = cast("UUID", await scalar(engine, "SELECT id FROM outbox"))

    assert await workers.retry_event(settings, event_id) is True
    assert await workers.retry_event(settings, event_id) is False

    stop = asyncio.Event()
    task = asyncio.create_task(
        workers.serve(settings, "relay", stop, ready_file=tmp_path / "ready", interval=0.2),
    )
    try:
        await eventually(
            lambda: scalar(engine, "SELECT state FROM outbox WHERE id = :id", id=event_id),
            lambda state: state == "delivered",
        )
    finally:
        stop.set()
        await task
