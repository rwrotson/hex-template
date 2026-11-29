from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final

import structlog
from pydantic import BaseModel
from starlette.responses import JSONResponse

PROBLEM_MEDIA_TYPE: Final[str] = "application/problem+json"


class Problem(BaseModel):
    """RFC 9457 problem details with a machine-readable `code`, returned for every error."""

    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: Any = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None


def problem(
    status: int,
    *,
    code: str | None = None,
    detail: object = None,
    instance: str | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> Problem:
    """Describe an error with the current request ID; `code` defaults to the status name."""
    return Problem(
        title=HTTPStatus(status).phrase,
        status=status,
        code=code or HTTPStatus(status).name,
        detail=detail,
        instance=instance,
        request_id=structlog.contextvars.get_contextvars().get("request_id"),
        errors=errors,
    )


def problem_response(details: Problem, headers: Mapping[str, str] | None = None) -> JSONResponse:
    """Render problem details as an `application/problem+json` response."""
    return JSONResponse(
        details.model_dump(mode="json", exclude_none=True),
        status_code=details.status,
        headers=headers,
        media_type=PROBLEM_MEDIA_TYPE,
    )
