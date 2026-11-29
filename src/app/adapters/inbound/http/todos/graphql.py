from datetime import datetime
from typing import Self
from uuid import UUID

import strawberry

from app.adapters.inbound.http.graphql import GQLInfo
from app.adapters.inbound.http.pagination import DEFAULT_LIMIT
from app.adapters.inbound.http.todos.rest import READ_SCOPE, WRITE_SCOPE
from app.application.todos.use_cases import (
    CompleteTodo,
    CreateTodo,
    GetHistory,
    GetTodo,
    ListTodos,
)
from app.domain.errors import InvalidInputError
from app.domain.todos.model import Todo, TodoEvent, TodoStatus

strawberry.enum(TodoStatus)


@strawberry.type
class TodoNode:
    """A todo in GraphQL responses."""

    id: UUID
    title: str
    description: str | None
    status: TodoStatus
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, todo: Todo) -> Self:
        """Map a domain todo to its GraphQL type."""
        return cls(
            id=todo.id,
            title=todo.title,
            description=todo.description,
            status=todo.status,
            version=todo.version,
            created_at=todo.created_at,
            updated_at=todo.updated_at,
        )


@strawberry.type
class TodoPage:
    """One page of todos; `has_more` reports whether a further page exists."""

    items: list[TodoNode]
    offset: int
    limit: int
    has_more: bool


@strawberry.type
class TodoEventNode:
    """A recorded change of one todo version."""

    event_id: UUID
    todo_id: UUID
    version: int
    occurred_at: datetime
    type: str
    status: TodoStatus

    @classmethod
    def of(cls, event: TodoEvent) -> Self:
        """Map a domain event to its GraphQL type."""
        return cls(
            event_id=event.event_id,
            todo_id=event.todo_id,
            version=event.version,
            occurred_at=event.occurred_at,
            type=event.type,
            status=event.status,
        )


@strawberry.type
class TodoEventPage:
    """One page of todo events, newest first."""

    items: list[TodoEventNode]
    offset: int
    limit: int
    has_more: bool


@strawberry.type
class TodoQuery:
    """Read todos; requires the `todos:read` scope."""

    @strawberry.field
    async def todo(self, info: GQLInfo, id: UUID) -> TodoNode:  # noqa: A002 - GraphQL argument
        """Return a todo by ID."""
        await info.context.require(READ_SCOPE)
        async with info.context.scope() as request:
            return TodoNode.of(await (await request.get(GetTodo))(id))

    @strawberry.field
    async def todos(
        self,
        info: GQLInfo,
        status: TodoStatus | None = None,
        offset: int = 0,
        limit: int = DEFAULT_LIMIT,
    ) -> TodoPage:
        """List todos in creation order."""
        await info.context.require(READ_SCOPE)
        async with info.context.scope() as request:
            todos = await (await request.get(ListTodos))(status, offset, limit)
        return TodoPage(
            items=[TodoNode.of(todo) for todo in todos[:limit]],
            offset=offset,
            limit=limit,
            has_more=len(todos) > limit,
        )


@strawberry.type
class TodoHistoryQuery:
    """Read the todo history; merged into the schema only when the history is wired."""

    @strawberry.field
    async def todo_history(
        self,
        info: GQLInfo,
        id: UUID,  # noqa: A002 - GraphQL argument
        offset: int = 0,
        limit: int = DEFAULT_LIMIT,
    ) -> TodoEventPage:
        """List the recorded events of a todo, newest first; the projection lags behind writes."""
        await info.context.require(READ_SCOPE)
        async with info.context.scope() as request:
            events = await (await request.get(GetHistory))(id, offset, limit)
        return TodoEventPage(
            items=[TodoEventNode.of(event) for event in events[:limit]],
            offset=offset,
            limit=limit,
            has_more=len(events) > limit,
        )


@strawberry.type
class TodoMutation:
    """Change todos; requires the `todos:write` scope."""

    @strawberry.mutation
    async def create_todo(
        self,
        info: GQLInfo,
        id: UUID,  # noqa: A002 - GraphQL argument
        title: str,
        description: str | None = None,
    ) -> TodoNode:
        """Create a todo; a retry with the same ID and content returns the stored one."""
        await info.context.require(WRITE_SCOPE)
        async with info.context.scope() as request:
            todo, _ = await (await request.get(CreateTodo))(id, title, description)
        return TodoNode.of(todo)

    @strawberry.mutation
    async def complete_todo(
        self,
        info: GQLInfo,
        id: UUID,  # noqa: A002 - GraphQL argument
        expected_version: int,
    ) -> TodoNode:
        """Complete an open todo at the expected version."""
        await info.context.require(WRITE_SCOPE)
        if expected_version < 1:
            raise InvalidInputError("Expected version must be 1 or greater")
        async with info.context.scope() as request:
            return TodoNode.of(await (await request.get(CompleteTodo))(id, expected_version))
