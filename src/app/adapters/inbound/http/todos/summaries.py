from typing import Final
from uuid import UUID

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, JsonValue

from app.adapters.inbound.http.auth import CurrentPrincipal
from app.adapters.inbound.http.errors import PROBLEM_RESPONSES, problem_responses
from app.application.ports import Job, JobStatus
from app.application.todos.use_cases import GetSummary, RequestSummary

JOBS_SCOPE: Final[str] = "jobs:manage"

router = APIRouter(
    prefix="/api/v1/todo-summaries",
    tags=["todo-summaries"],
    route_class=DishkaRoute,
    responses={**PROBLEM_RESPONSES, **problem_responses(401, 403)},
)


class SummaryRequest(BaseModel):
    """A summary job with a client-chosen ID."""

    model_config = ConfigDict(extra="forbid")

    id: UUID


class JobResponse(BaseModel):
    """State of a background job; `result` is set once it succeeded."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: JobStatus
    result: JsonValue = None


def job_response(job: Job) -> JobResponse:
    """Map a job to its HTTP response."""
    return JobResponse.model_validate(job)


@router.post("", status_code=202)
async def request(
    body: SummaryRequest,
    principal: CurrentPrincipal,
    request_summary: FromDishka[RequestSummary],
) -> JobResponse:
    """Start a job that counts todos by status; a retry returns the same job."""
    owner = principal.require(JOBS_SCOPE).subject
    return job_response(await request_summary(body.id, owner))


@router.get("/{job_id}", responses=problem_responses(404))
async def read(
    job_id: UUID,
    principal: CurrentPrincipal,
    get_summary: FromDishka[GetSummary],
) -> JobResponse:
    """Return a summary job of the caller."""
    owner = principal.require(JOBS_SCOPE).subject
    return job_response(await get_summary(job_id, owner))
