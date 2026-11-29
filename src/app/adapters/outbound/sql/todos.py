from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import final, override
from uuid import UUID

from sqlalchemy import DateTime, Index, String, Text, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.outbound.sql.base import Base
from app.adapters.outbound.sql.unit_of_work import SQLUnitOfWork
from app.application.todos.ports import TodoRepository, TodoUnitOfWork
from app.core.metrics import observe_database_operation
from app.domain.todos.model import TITLE_MAX_LENGTH, Todo, TodoEvent, TodoStatus

BACKEND = "postgres"


class TodoRow(Base):
    """Stored todo; `version` guards concurrent updates."""

    __tablename__ = "todos"
    __table_args__ = (
        Index("ix_todos_created", "created_at", "id"),
        Index("ix_todos_status_created", "status", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(TITLE_MAX_LENGTH))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    version: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def to_domain(self) -> Todo:
        """Rebuild the domain entity."""
        return Todo(
            self.id,
            self.title,
            self.description,
            TodoStatus(self.status),
            self.version,
            self.created_at,
            self.updated_at,
        )


def values_of(todo: Todo) -> dict[str, object]:
    """Column values of a todo; the status is stored as its string value."""
    return {**asdict(todo), "status": todo.status.value}


@final
class SQLTodoRepository(TodoRepository):
    """Todos in one SQL transaction; every statement sees the transaction's own changes."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @override
    async def get(self, todo_id: UUID) -> Todo | None:
        """Find a todo by ID."""
        async with observe_database_operation(BACKEND, "todos.get"):
            row = await self._session.scalar(
                select(TodoRow)
                .where(TodoRow.id == todo_id)
                .execution_options(populate_existing=True),
            )
        return row.to_domain() if row else None

    @override
    async def insert(self, todo: Todo) -> bool:
        """Insert a todo unless its ID exists."""
        statement = (
            insert(TodoRow)
            .values(values_of(todo))
            .on_conflict_do_nothing(index_elements=[TodoRow.id])
            .returning(TodoRow.id)
        )
        async with observe_database_operation(BACKEND, "todos.insert"):
            result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

    @override
    async def replace(self, todo: Todo, expected_version: int) -> bool:
        """Update a todo if its stored version is `expected_version`."""
        statement = (
            update(TodoRow)
            .where(TodoRow.id == todo.id, TodoRow.version == expected_version)
            .values(values_of(todo))
            .returning(TodoRow.id)
        )
        async with observe_database_operation(BACKEND, "todos.replace"):
            result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

    @override
    async def page(self, status: TodoStatus | None, offset: int, limit: int) -> Sequence[Todo]:
        """Return todos in creation order, optionally of one status."""
        query = select(TodoRow).order_by(TodoRow.created_at, TodoRow.id)
        if status is not None:
            query = query.where(TodoRow.status == status.value)
        async with observe_database_operation(BACKEND, "todos.page"):
            rows = await self._session.scalars(query.offset(offset).limit(limit))
        return [row.to_domain() for row in rows]

    @override
    async def counts(self) -> Mapping[TodoStatus, int]:
        """Count todos by status."""
        statement = select(TodoRow.status, func.count()).group_by(TodoRow.status)
        async with observe_database_operation(BACKEND, "todos.counts"):
            result = await self._session.execute(statement)
        return {TodoStatus(status): count for status, count in result}


@final
class SQLTodoUnitOfWork(SQLUnitOfWork, TodoUnitOfWork):
    """Todo transaction that stages todo events as outbox rows."""

    def __init__(self, session: AsyncSession, *, stage_events: bool) -> None:
        super().__init__(session, stage_events=stage_events)
        self._todos = SQLTodoRepository(session)

    @property
    @override
    def todos(self) -> SQLTodoRepository:
        """Expose the repository bound to this transaction."""
        return self._todos

    @override
    async def add_event(self, event: TodoEvent) -> None:
        """Stage the event in the outbox when an events component is configured."""
        self.stage(
            event.event_id,
            str(event.todo_id),
            {
                "event_id": str(event.event_id),
                "todo_id": str(event.todo_id),
                "version": event.version,
                "occurred_at": event.occurred_at.isoformat(),
                "type": event.type,
                "status": event.status.value,
            },
            event.occurred_at,
        )
