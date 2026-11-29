from datetime import datetime
from typing import Final
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from app.adapters.inbound.http.auth import CurrentPrincipal
from app.adapters.inbound.http.errors import PROBLEM_RESPONSES, problem_responses
from app.adapters.inbound.http.pagination import DEFAULT_LIMIT, Limit, Offset, Page, paginate
from app.application.todos.use_cases import CompleteTodo, CreateTodo, GetTodo, ListTodos
from app.domain.todos.model import Todo, TodoStatus

READ_SCOPE: Final[str] = "todos:read"
WRITE_SCOPE: Final[str] = "todos:write"

router = APIRouter(
    prefix="/api/v1/todos",
    tags=["todos"],
    route_class=DishkaRoute,
    responses={**PROBLEM_RESPONSES, **problem_responses(401, 403)},
)


class CreateTodoRequest(BaseModel):
    """A todo with a client-chosen ID, so a retried request is idempotent."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    title: str
    description: str | None = None


class CompleteTodoRequest(BaseModel):
    """The version the client saw before completing the todo."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class TodoResponse(BaseModel):
    """A todo in HTTP responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: str | None
    status: TodoStatus
    version: int
    created_at: datetime
    updated_at: datetime


def todo_response(todo: Todo) -> TodoResponse:
    """Map a domain todo to its HTTP response."""
    return TodoResponse.model_validate(todo)


@router.post(
    "",
    status_code=201,
    responses={
        200: {"model": TodoResponse, "description": "Existing todo"},
        **problem_responses(409),
    },
)
async def create(
    body: CreateTodoRequest,
    response: Response,
    principal: CurrentPrincipal,
    create_todo: FromDishka[CreateTodo],
) -> TodoResponse:
    """Create a todo; a retry with the same ID and content returns it with 200."""
    principal.require(WRITE_SCOPE)
    todo, created = await create_todo(body.id, body.title, body.description)
    if not created:
        response.status_code = 200
    return todo_response(todo)


@router.get("", name="list")
async def list_page(
    principal: CurrentPrincipal,
    list_todos: FromDishka[ListTodos],
    status: TodoStatus | None = None,
    offset: Offset = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[TodoResponse]:
    """List todos in creation order."""
    principal.require(READ_SCOPE)
    todos = await list_todos(status, offset, limit)
    return paginate([todo_response(todo) for todo in todos], offset, limit)


@router.get("/{todo_id}", responses=problem_responses(404))
async def read(
    todo_id: UUID,
    principal: CurrentPrincipal,
    get_todo: FromDishka[GetTodo],
) -> TodoResponse:
    """Return a todo by ID."""
    principal.require(READ_SCOPE)
    return todo_response(await get_todo(todo_id))


@router.post("/{todo_id}/complete", responses=problem_responses(404, 409))
async def complete(
    todo_id: UUID,
    body: CompleteTodoRequest,
    principal: CurrentPrincipal,
    complete_todo: FromDishka[CompleteTodo],
) -> TodoResponse:
    """Complete an open todo at the expected version."""
    principal.require(WRITE_SCOPE)
    return todo_response(await complete_todo(todo_id, body.expected_version))
