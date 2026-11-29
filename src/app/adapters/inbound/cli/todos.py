from typing import Annotated
from uuid import UUID, uuid4

import typer

from app.adapters.inbound.cli.runtime import emit, invoke, paginate
from app.application.todos.use_cases import (
    MAX_PAGE_SIZE,
    CompleteTodo,
    CreateTodo,
    GetHistory,
    GetTodo,
    ListTodos,
)
from app.domain.todos.model import TodoStatus

DEFAULT_LIMIT = 20

Offset = Annotated[int, typer.Option(min=0, help="Number of items to skip")]
Limit = Annotated[int, typer.Option(min=1, max=MAX_PAGE_SIZE, help="Maximum number of items")]


def create(
    ctx: typer.Context,
    title: str,
    description: Annotated[str | None, typer.Option()] = None,
    id: Annotated[  # noqa: A002 - CLI option name
        UUID | None,
        typer.Option(help="Todo ID; repeat it to retry idempotently"),
    ] = None,
) -> None:
    """Create a todo; a retry with the same --id and content returns the stored todo."""
    todo_id = id or uuid4()
    todo, _ = invoke(ctx, CreateTodo, lambda use: use(todo_id, title, description))
    emit(todo)


def get(ctx: typer.Context, id: UUID) -> None:  # noqa: A002 - CLI argument name
    """Show one todo."""
    emit(invoke(ctx, GetTodo, lambda use: use(id)))


def list_todos(
    ctx: typer.Context,
    status: Annotated[TodoStatus | None, typer.Option()] = None,
    offset: Offset = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> None:
    """List todos in creation order, optionally filtered by status."""
    todos = invoke(ctx, ListTodos, lambda use: use(status, offset, limit))
    emit(paginate(todos, offset, limit))


def complete(
    ctx: typer.Context,
    id: UUID,  # noqa: A002 - CLI argument name
    expected_version: Annotated[int, typer.Option(min=1, help="Version the todo is known at")],
) -> None:
    """Complete a todo if it is still at the expected version."""
    emit(invoke(ctx, CompleteTodo, lambda use: use(id, expected_version)))


def history(
    ctx: typer.Context,
    id: UUID,  # noqa: A002 - CLI argument name
    offset: Offset = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> None:
    """Show the recorded events of a todo, newest first."""
    events = invoke(ctx, GetHistory, lambda use: use(id, offset, limit))
    emit(paginate(events, offset, limit))


def todos_commands(*, with_history: bool) -> typer.Typer:
    """Build the `todos` command group; `history` exists only when the history is wired."""
    group = typer.Typer(help="Manage todos.", no_args_is_help=True)
    group.command()(create)
    group.command()(get)
    group.command("list")(list_todos)
    group.command()(complete)
    if with_history:
        group.command()(history)
    return group
