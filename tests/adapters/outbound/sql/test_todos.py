from datetime import UTC, datetime
from typing import Final, cast, override
from uuid import uuid4

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import ClauseElement
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.adapters.outbound.sql.outbox import OutboxRow
from app.adapters.outbound.sql.todos import SQLTodoRepository, SQLTodoUnitOfWork, TodoRow
from app.adapters.wire.todos import TodoEventData
from app.application.errors import DependencyUnavailableError
from app.domain.todos.model import Todo, TodoEvent, TodoStatus
from tests.adapters.outbound.sql.fakes import FakeResult, FakeSession

DIALECT: Final = create_async_engine("postgresql+psycopg://").dialect
NOW = datetime(2026, 1, 1, tzinfo=UTC)
TODO = Todo.create(uuid4(), "Todo", "details", NOW)


def sql(statement: ClauseElement) -> str:
    """Render a statement for PostgreSQL."""
    return str(statement.compile(dialect=DIALECT))


def row_of(todo: Todo) -> TodoRow:
    """Build the stored row of a todo."""
    return TodoRow(
        id=todo.id,
        title=todo.title,
        description=todo.description,
        status=todo.status.value,
        version=todo.version,
        created_at=todo.created_at,
        updated_at=todo.updated_at,
    )


def repository(session: FakeSession) -> SQLTodoRepository:
    """Build a repository over a recording session."""
    return SQLTodoRepository(cast("AsyncSession", session))


async def test_get_maps_a_row_to_the_domain_entity() -> None:
    session = FakeSession([row_of(TODO)], [])

    assert await repository(session).get(TODO.id) == TODO
    assert await repository(session).get(uuid4()) is None
    assert "FROM todos" in sql(session.statements[0])


async def test_insert_reports_whether_the_id_was_new() -> None:
    session = FakeSession([TODO.id], [])

    assert await repository(session).insert(TODO)
    assert not await repository(session).insert(TODO)
    assert "ON CONFLICT (id) DO NOTHING" in sql(session.statements[0])


async def test_replace_reports_whether_the_version_matched() -> None:
    session = FakeSession([TODO.id], [])

    assert await repository(session).replace(TODO.complete(NOW), 1)
    assert not await repository(session).replace(TODO.complete(NOW), 5)
    assert "todos.version = " in sql(session.statements[0])


async def test_page_filters_orders_and_windows() -> None:
    session = FakeSession([row_of(TODO)], [])

    todos = await repository(session).page(TodoStatus.OPEN, 5, 10)
    await repository(session).page(None, 0, 10)

    assert todos == [TODO]
    filtered, unfiltered = (sql(statement) for statement in session.statements)
    assert "todos.status = " in filtered
    assert "ORDER BY todos.created_at, todos.id" in filtered
    assert "todos.status = " not in unfiltered


async def test_counts_group_by_status() -> None:
    session = FakeSession([("open", 2), ("done", 1)])

    assert await repository(session).counts() == {TodoStatus.OPEN: 2, TodoStatus.DONE: 1}


async def test_operations_are_observed() -> None:
    labels = {"backend": "postgres", "operation": "todos.counts", "result": "ok"}
    before = REGISTRY.get_sample_value("app_database_operations_total", labels) or 0

    await repository(FakeSession([])).counts()

    assert REGISTRY.get_sample_value("app_database_operations_total", labels) == before + 1


async def test_add_event_stages_the_wire_payload_in_the_outbox() -> None:
    session = FakeSession()
    event = TodoEvent.of(TODO, "todo.created")

    uow = SQLTodoUnitOfWork(cast("AsyncSession", session), stage_events=True)
    await uow.add_event(event)

    (row,) = session.added
    assert isinstance(row, OutboxRow)
    assert row.id == event.event_id
    assert row.key == str(TODO.id)
    assert row.payload == {
        "event_id": str(event.event_id),
        "todo_id": str(TODO.id),
        "version": 1,
        "occurred_at": "2026-01-01T00:00:00Z",
        "type": "todo.created",
        "status": "open",
        "schema_version": 1,
    }
    assert TodoEventData.model_validate(row.payload).to_domain() == event
    assert uow.todos is uow.todos


class DownSession(FakeSession):
    """Session whose database is unreachable."""

    @override
    async def execute(self, statement: ClauseElement) -> FakeResult:
        """Fail like a refused connection."""
        raise OperationalError("SELECT", {}, OSError("refused"))

    @override
    async def scalar(self, statement: ClauseElement) -> object | None:
        """Fail like a refused connection."""
        raise OperationalError("SELECT", {}, OSError("refused"))

    @override
    async def scalars(self, statement: ClauseElement) -> list[object]:
        """Fail like a refused connection."""
        raise OperationalError("SELECT", {}, OSError("refused"))

    @override
    async def commit(self) -> None:
        """Fail like a refused connection."""
        raise OperationalError("COMMIT", {}, OSError("refused"))


async def test_an_unreachable_database_is_an_unavailable_dependency() -> None:
    down = repository(DownSession())
    unit_of_work = SQLTodoUnitOfWork(cast("AsyncSession", DownSession()), stage_events=False)

    for call in (
        down.get(TODO.id),
        down.insert(TODO),
        down.replace(TODO, 1),
        down.page(None, 0, 10),
        down.counts(),
        unit_of_work.commit(),
    ):
        with pytest.raises(DependencyUnavailableError, match="OperationalError"):
            await call
