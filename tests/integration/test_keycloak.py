import os
from collections.abc import Iterator
from http import HTTPStatus
from typing import Final
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Client

from app.bootstrap.http import create_app
from app.config import AuthSettings, Settings

ISSUER: Final[str | None] = os.environ.get("APP_AUTH__ISSUER")
JWKS_URL: Final[str | None] = os.environ.get("APP_AUTH__JWKS_URL")
AUDIENCE: Final[str | None] = os.environ.get("APP_AUTH__AUDIENCE")
# The development realm of deploy/keycloak/realm.json; its secret is public and local only.
SECRET: Final[str] = "local-development-only"

pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.skipif(
        None in (ISSUER, JWKS_URL, AUDIENCE),
        reason="APP_AUTH__ISSUER, __JWKS_URL and __AUDIENCE are not set; Keycloak tests need it",
    ),
]


def fetch_token(client_id: str) -> str:
    """Request a client-credentials token from the development realm."""
    with Client() as http:
        response = http.post(
            f"{ISSUER}/protocol/openid-connect/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": SECRET,
            },
        )
    response.raise_for_status()
    return str(response.json()["access_token"])


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(issuer=ISSUER, jwks_url=JWKS_URL, audience=AUDIENCE),
    )
    with TestClient(create_app(settings), base_url="http://localhost") as test_client:
        yield test_client


def test_keycloak_tokens_are_verified_and_scoped(client: TestClient) -> None:
    full = {"Authorization": f"Bearer {fetch_token('hex-app-local')}"}
    reader = {"Authorization": f"Bearer {fetch_token('hex-app-reader')}"}
    body = {"id": str(uuid4()), "title": "From Keycloak"}

    assert client.get("/ready").json()["dependencies"] == {"auth": "ok"}
    assert client.get("/api/v1/todos").status_code == HTTPStatus.UNAUTHORIZED
    assert client.post("/api/v1/todos", json=body, headers=reader).status_code == 403
    assert client.post("/api/v1/todos", json=body, headers=full).status_code == 201
    assert client.get("/api/v1/todos", headers=reader).status_code == HTTPStatus.OK
    done = client.post(
        f"/api/v1/todos/{body['id']}/complete", json={"expected_version": 1}, headers=full
    )
    assert done.status_code == HTTPStatus.OK
