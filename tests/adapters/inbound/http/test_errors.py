from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.http.auth import ForbiddenError, UnauthenticatedError
from app.adapters.inbound.http.errors import error_kind
from app.application.errors import (
    ApplicationError,
    ConflictError,
    DependencyUnavailableError,
    NotFoundError,
)
from app.application.todos.use_cases import TodoNotFoundError
from app.domain.errors import DomainError, InvalidInputError, InvalidStateError


def log_events(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    """Extract structured events from captured log records."""
    return [record.msg for record in caplog.records if isinstance(record.msg, dict)]


def test_validation_error_is_problem_json(local_client: TestClient) -> None:
    response = local_client.post("/api/v1/todos", json={"title": "No ID"})

    assert response.status_code == 422
    assert response.headers["Content-Type"] == "application/problem+json"
    problem = response.json()
    assert problem["title"] == "Unprocessable Content"
    assert problem["code"] == "INVALID_INPUT"
    assert problem["instance"] == "/api/v1/todos"
    assert problem["request_id"] == response.headers["X-Request-ID"]
    assert problem["errors"][0]["loc"] == ["body", "id"]


def test_unknown_route_is_problem_json(client: TestClient) -> None:
    response = client.get("/missing")

    assert response.status_code == 404
    assert response.json()["title"] == "Not Found"
    assert response.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (InvalidInputError("bad"), 422, "INVALID_INPUT"),
        (InvalidStateError("bad"), 409, "INVALID_STATE"),
        (NotFoundError("bad"), 404, "NOT_FOUND"),
        (ConflictError("bad"), 409, "CONFLICT"),
        (DependencyUnavailableError("bad"), 503, "UNAVAILABLE"),
        (ForbiddenError("bad"), 403, "FORBIDDEN"),
    ],
)
def test_expected_errors_map_to_problems(
    app: FastAPI,
    client: TestClient,
    error: Exception,
    status: int,
    code: str,
) -> None:
    @app.get("/fail")
    async def fail() -> None:
        raise error

    response = client.get("/fail")

    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.json()["detail"] == "bad"
    assert "WWW-Authenticate" not in response.headers


def test_unauthenticated_error_carries_a_bearer_challenge(app: FastAPI, client: TestClient) -> None:
    @app.get("/fail")
    async def fail() -> None:
        raise UnauthenticatedError("no token")

    response = client.get("/fail")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_unhandled_error_is_logged_once_with_request_id(
    app: FastAPI,
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    request_id = str(uuid4())
    response = client.get("/boom", headers={"X-Request-ID": request_id})

    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == request_id
    assert "secret internals" not in response.text
    assert response.json()["request_id"] == request_id
    assert response.json()["code"] == "INTERNAL"

    events = log_events(caplog)
    errors = [event for event in events if event["event"] == "unhandled_error"]
    assert len(errors) == 1
    assert errors[0]["request_id"] == request_id
    access = [event for event in events if event["event"] == "http_request"]
    assert access[-1]["status"] == 500


def test_access_log_skips_probes_and_records_client(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.clear()
    client.get("/live")
    client.get("/ready")
    client.get("/api/v1/todos")

    access = [e for e in log_events(caplog) if e["event"] == "http_request"]
    assert [event["route"] for event in access] == ["/api/v1/todos"]
    assert access[0]["client"] == "testclient"


def test_error_kind_resolves_subclasses() -> None:
    assert error_kind(TodoNotFoundError(uuid4())) == (404, "NOT_FOUND")
    assert error_kind(ApplicationError("x")) == (500, "INTERNAL")
    assert error_kind(DomainError("x")) == (500, "INTERNAL")


def test_documented_problem_statuses_have_handlers(app: FastAPI) -> None:
    handled = {401, 403, 404, 409, 422, 500, 503}
    for path, item in app.openapi()["paths"].items():
        for operation in item.values():
            statuses = {int(status) for status in operation["responses"] if status.isdigit()}
            errors = {status for status in statuses if status >= 400}
            assert errors <= handled, path
            if path.startswith("/api/v1"):
                assert {401, 403, 422, 500, 503} <= errors, path
