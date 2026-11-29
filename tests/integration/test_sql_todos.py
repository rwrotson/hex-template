from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.adapters.outbound.sql.outbox import OutboxRow
from app.adapters.outbound.sql.todos import SQLTodoUnitOfWork
from app.application.todos.ports import TodoUnitOfWork
from app.bootstrap.http import create_app
from app.config import AuthSettings, PostgresSettings, Settings
from app.domain.todos.model import Todo, TodoEvent
from tests.contracts.todo_unit_of_work import TodoUnitOfWorkContract, UnitOfWorkFactory

pytestmark = pytest.mark.enable_socket


@dataclass(frozen=True, slots=True)
class Database:
    """Clean database handles for one test."""

    engine: AsyncEngine
    sessions: async_sessionmaker[AsyncSession]


@pytest.fixture
async def database(postgres_dsn: str) -> AsyncIterator[Database]:
    engine = create_async_engine(postgres_dsn)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE todos, outbox"))
    yield Database(engine, async_sessionmaker(engine, expire_on_commit=False))
    await engine.dispose()


class TestSQLTodoUnitOfWork(TodoUnitOfWorkContract):
    @pytest.fixture
    async def unit_of_work_factory(self, database: Database) -> AsyncIterator[UnitOfWorkFactory]:
        opened: list[AsyncSession] = []

        def factory() -> TodoUnitOfWork:
            session = database.sessions()
            opened.append(session)
            return SQLTodoUnitOfWork(session, stage_events=False)

        yield factory

        for session in opened:
            await session.close()


async def outbox_count(database: Database) -> int:
    async with database.sessions() as session:
        return await session.scalar(select(func.count()).select_from(OutboxRow)) or 0


async def test_events_are_staged_in_the_outbox_with_the_change(database: Database) -> None:
    todo = Todo.create(uuid4(), "Todo", None, datetime.now(UTC))
    event = TodoEvent.of(todo, "todo.created")

    async with database.sessions() as session, SQLTodoUnitOfWork(session, stage_events=True) as uow:
        await uow.todos.insert(todo)
        await uow.add_event(event)
        await uow.commit()

    async with database.sessions() as session:
        row = await session.get(OutboxRow, event.event_id)
    assert row is not None
    assert (row.key, row.state, row.attempts) == (str(todo.id), "pending", 0)
    assert row.payload["type"] == "todo.created"


async def test_rolled_back_events_and_disabled_staging_leave_the_outbox_empty(
    database: Database,
) -> None:
    todo = Todo.create(uuid4(), "Todo", None, datetime.now(UTC))
    event = TodoEvent.of(todo, "todo.created")

    async with database.sessions() as session, SQLTodoUnitOfWork(session, stage_events=True) as uow:
        await uow.add_event(event)
    async with (
        database.sessions() as session,
        SQLTodoUnitOfWork(session, stage_events=False) as uow,
    ):
        await uow.add_event(event)
        await uow.commit()

    assert await outbox_count(database) == 0


@pytest.fixture
def local_postgres_client(postgres_dsn: str) -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(disabled=True),
        postgres=PostgresSettings(dsn=SecretStr(postgres_dsn)),
    )
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        yield client


@pytest.mark.usefixtures("database")
def test_api_persists_todos_and_reports_the_database_ready(
    local_postgres_client: TestClient,
) -> None:
    todo_id = str(uuid4())

    created = local_postgres_client.post("/api/v1/todos", json={"id": todo_id, "title": "Todo"})
    completed = local_postgres_client.post(
        f"/api/v1/todos/{todo_id}/complete",
        json={"expected_version": 1},
    )
    stale = local_postgres_client.post(
        f"/api/v1/todos/{todo_id}/complete",
        json={"expected_version": 1},
    )
    ready = local_postgres_client.get("/ready")

    assert created.status_code == 201
    assert completed.json()["version"] == 2
    assert stale.status_code == 409
    assert ready.json() == {"status": "ok", "dependencies": {"postgres": "ok"}}
