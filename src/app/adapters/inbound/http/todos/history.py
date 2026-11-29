from datetime import datetime
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.adapters.inbound.http.auth import CurrentPrincipal
from app.adapters.inbound.http.errors import PROBLEM_RESPONSES, problem_responses
from app.adapters.inbound.http.pagination import DEFAULT_LIMIT, Limit, Offset, Page, paginate
from app.adapters.inbound.http.todos.rest import READ_SCOPE
from app.application.todos.use_cases import GetHistory
from app.domain.todos.model import TodoEventType, TodoStatus

router = APIRouter(
    prefix="/api/v1/todos",
    tags=["todos"],
    route_class=DishkaRoute,
    responses={**PROBLEM_RESPONSES, **problem_responses(401, 403)},
)


class TodoEventResponse(BaseModel):
    """A recorded change of one todo version."""

    model_config = ConfigDict(from_attributes=True)

    event_id: UUID
    todo_id: UUID
    version: int
    occurred_at: datetime
    type: TodoEventType
    status: TodoStatus


@router.get("/{todo_id}/history", name="history", responses=problem_responses(404, 503))
async def history(
    todo_id: UUID,
    principal: CurrentPrincipal,
    get_history: FromDishka[GetHistory],
    offset: Offset = 0,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[TodoEventResponse]:
    """List the recorded events of a todo, newest first; the projection lags behind writes."""
    principal.require(READ_SCOPE)
    events = await get_history(todo_id, offset, limit)
    return paginate([TodoEventResponse.model_validate(event) for event in events], offset, limit)
