from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import Response

from app.adapters.inbound.http.auth import ForbiddenError, UnauthenticatedError
from app.adapters.inbound.http.problems import (
    PROBLEM_MEDIA_TYPE,
    Problem,
    problem,
    problem_response,
)
from app.application.errors import ConflictError, DependencyUnavailableError, NotFoundError
from app.domain.errors import InvalidInputError, InvalidStateError

INTERNAL: Final[tuple[int, str]] = (500, "INTERNAL")
BEARER_CHALLENGE: Final[Mapping[str, str]] = {"WWW-Authenticate": "Bearer"}

# Subclasses inherit the status and code of their nearest mapped base class.
ERRORS: Final[Mapping[type[Exception], tuple[int, str]]] = {
    InvalidInputError: (422, "INVALID_INPUT"),
    UnauthenticatedError: (401, "UNAUTHENTICATED"),
    ForbiddenError: (403, "FORBIDDEN"),
    NotFoundError: (404, "NOT_FOUND"),
    ConflictError: (409, "CONFLICT"),
    InvalidStateError: (409, "INVALID_STATE"),
    DependencyUnavailableError: (503, "UNAVAILABLE"),
}


def problem_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """Document error statuses as problem details in OpenAPI."""
    content = {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}}
    return {
        status: {"model": Problem, "description": HTTPStatus(status).phrase, "content": content}
        for status in statuses
    }


PROBLEM_RESPONSES: Final[dict[int | str, dict[str, Any]]] = problem_responses(422, 500, 503)


def error_kind(exc: Exception) -> tuple[int, str]:
    """Resolve the status and code of an error from the nearest mapped base class."""
    for cls in type(exc).__mro__:
        if cls in ERRORS:
            return ERRORS[cls]
    return INTERNAL


async def http_error(request: Request, exc: Exception) -> Response:
    """Render an HTTP exception as a problem response."""
    if not isinstance(exc, HTTPException):
        raise TypeError("Expected HTTPException")
    details = problem(exc.status_code, detail=exc.detail, instance=request.url.path)
    return problem_response(details, exc.headers)


async def validation_error(request: Request, exc: Exception) -> Response:
    """Render request validation failures as problem responses."""
    if not isinstance(exc, RequestValidationError):
        raise TypeError("Expected RequestValidationError")
    details = problem(
        422,
        code="INVALID_INPUT",
        detail="Request validation failed",
        instance=request.url.path,
        errors=jsonable_encoder(exc.errors()),
    )
    return problem_response(details)


async def expected_error(request: Request, exc: Exception) -> Response:
    """Render a domain, application or authentication error as a problem response."""
    status, code = error_kind(exc)
    details = problem(status, code=code, detail=str(exc), instance=request.url.path)
    return problem_response(
        details, BEARER_CHALLENGE if status == HTTPStatus.UNAUTHORIZED else None
    )


def register_error_handlers(application: FastAPI) -> None:
    """Render HTTP, validation and expected errors as RFC 9457 problem details."""
    application.add_exception_handler(HTTPException, http_error)
    application.add_exception_handler(RequestValidationError, validation_error)
    for error_type in ERRORS:
        application.add_exception_handler(error_type, expected_error)
