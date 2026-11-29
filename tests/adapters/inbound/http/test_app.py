from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.bootstrap.http import create_app
from app.config import PostgresSettings, Settings


def test_live(client: TestClient) -> None:
    assert client.get("/live").json() == {"status": "ok"}


def test_ready_without_dependencies(client: TestClient) -> None:
    assert client.get("/ready").json() == {"status": "ok", "dependencies": {}}


@pytest.mark.parametrize(
    "expected",
    [
        'route="/api/v1/todos"',
        "app_http_request_duration_seconds_bucket",
        "app_http_requests_in_progress",
    ],
)
def test_metrics_expose_http_series(client: TestClient, expected: str) -> None:
    client.get("/api/v1/todos")

    metrics = client.get("/metrics")

    assert metrics.status_code == 200
    assert expected in metrics.text


@pytest.mark.parametrize(
    ("header", "value"),
    [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "no-referrer"),
    ],
)
def test_security_headers(client: TestClient, header: str, value: str) -> None:
    assert client.get("/live").headers[header] == value


def test_valid_request_id_is_echoed(client: TestClient) -> None:
    request_id = str(uuid4())

    response = client.get("/live", headers={"X-Request-ID": request_id})

    assert response.headers["X-Request-ID"] == request_id


def test_invalid_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/live", headers={"X-Request-ID": "invalid"})
    assert response.headers["X-Request-ID"] != "invalid"


def test_trusted_hosts() -> None:
    settings = Settings(environment="test", allowed_hosts=["example.test"])

    with TestClient(create_app(settings)) as client:
        assert client.get("/live").status_code == 400
        assert client.get("/live", headers={"Host": "example.test"}).status_code == 200
        assert client.get("/live", headers={"Host": "127.0.0.1"}).status_code == 200


def test_cors_preflight_allows_configured_origin_and_headers() -> None:
    settings = Settings(environment="test", cors_origins=["https://app.example"])

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.options(
            "/api/v1/todos",
            headers={
                "Origin": "https://app.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )

    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "https://app.example"
    assert "authorization" in response.headers["Access-Control-Allow-Headers"].lower()


def test_docs_follow_environment(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200

    operations = {
        operation["operationId"]
        for path in client.get("/openapi.json").json()["paths"].values()
        for operation in path.values()
    }

    assert operations == {
        "health-live",
        "health-ready",
        "todos-create",
        "todos-list",
        "todos-read",
        "todos-complete",
        "todo-summaries-request",
        "todo-summaries-read",
    }

    with TestClient(
        create_app(
            Settings(
                environment="production",
                postgres=PostgresSettings(
                    dsn=SecretStr("postgresql+psycopg://app:app@localhost/app")
                ),
            ),
        ),
        base_url="http://localhost",
    ) as production:
        assert production.get("/docs").status_code == 404
        assert production.get("/openapi.json").status_code == 404
