from collections.abc import Iterator
from http import HTTPStatus
from uuid import uuid4

import pytest
from dishka import Provider, Scope, provide
from dishka.exceptions import NoFactoryError
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import AsyncClient
from prometheus_client import REGISTRY

from app.adapters.inbound.http.auth import Authenticator, RejectingAuthenticator
from app.adapters.inbound.http.jwt_verifier import JWTVerifier
from app.application.todos.ports import TodoHistory
from app.bootstrap import http
from app.bootstrap.auth import jwt_settings
from app.bootstrap.ioc import api_providers, make_container
from app.bootstrap.readiness import DependencyCheck
from app.config import Settings
from tests.adapters.inbound.http.jwks import FakeIssuer, auth_settings, bearer, jwk
from tests.adapters.inbound.http.test_history import history_settings
from tests.bootstrap.fakes import (
    FakeEngine,
    FakeMongoClient,
    with_engine,
    with_memory_todos,
    with_mongo,
)
from tests.fakes import MemoryHistory


def settings() -> Settings:
    return Settings(environment="test", readiness_cache_ttl=0, auth=auth_settings())


def app_for(
    monkeypatch: pytest.MonkeyPatch,
    issuer: FakeIssuer,
    config: Settings | None = None,
) -> FastAPI:
    """Create an application whose JWKS client talks to `issuer`."""
    monkeypatch.setattr(
        http,
        "make_container",
        lambda config, *extra: make_container(config, *extra, issuer.provider()),
    )
    return http.create_app(config or settings())


@pytest.fixture
def issuer() -> FakeIssuer:
    return FakeIssuer()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, issuer: FakeIssuer) -> Iterator[TestClient]:
    with TestClient(app_for(monkeypatch, issuer), base_url="http://localhost") as test_client:
        yield test_client


def new_todo() -> dict[str, str]:
    return {"id": str(uuid4()), "title": "Write tests"}


async def test_container_uses_the_verifier() -> None:
    container = make_container(settings(), *api_providers(settings()))

    assert isinstance(await container.get(Authenticator), JWTVerifier)
    await container.close()


async def test_only_the_api_installs_the_verifier() -> None:
    container = make_container(settings())

    assert isinstance(await container.get(Authenticator), RejectingAuthenticator)
    with pytest.raises(NoFactoryError):
        await container.get(JWTVerifier)
    assert {check.name for check in await container.get(list[DependencyCheck])} == set()
    await container.close()


def test_api_providers_are_empty_without_jwt() -> None:
    assert api_providers(Settings(environment="test")) == []


def test_missing_token_is_challenged(client: TestClient, issuer: FakeIssuer) -> None:
    response = client.get("/api/v1/todos")

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["code"] == "UNAUTHENTICATED"
    assert issuer.requests == 0


@pytest.mark.parametrize(
    "headers",
    [
        bearer(aud="other"),
        bearer(exp=1),
        bearer(seed=1),
        bearer(kid="unknown"),
        {"Authorization": "Bearer garbage"},
    ],
    ids=["audience", "expired", "signature", "kid", "garbage"],
)
def test_invalid_token_is_401(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/api/v1/todos", headers=headers)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["Content-Type"] == "application/problem+json"


def test_scopes_guard_todo_routes(client: TestClient) -> None:
    reader = bearer(scope="todos:read")
    writer = bearer(scope="todos:write")
    body = new_todo()

    assert client.get("/api/v1/todos", headers=reader).status_code == HTTPStatus.OK
    assert client.get("/api/v1/todos", headers=writer).status_code == HTTPStatus.FORBIDDEN
    assert client.post("/api/v1/todos", json=body, headers=reader).status_code == 403
    created = client.post("/api/v1/todos", json=body, headers=writer)
    assert created.status_code == HTTPStatus.CREATED
    done = client.post(
        f"/api/v1/todos/{body['id']}/complete", json={"expected_version": 1}, headers=reader
    )
    assert done.status_code == HTTPStatus.FORBIDDEN
    assert done.json()["code"] == "FORBIDDEN"
    assert client.get(f"/api/v1/todos/{body['id']}", headers=reader).status_code == 200


def test_scopes_guard_summary_routes(client: TestClient) -> None:
    manager = bearer(scope="jobs:manage")
    body = {"id": str(uuid4())}
    reader = bearer(scope="todos:read todos:write")

    assert client.post("/api/v1/todo-summaries", json=body, headers=reader).status_code == 403
    queued = client.post("/api/v1/todo-summaries", json=body, headers=manager)
    assert queued.status_code in {HTTPStatus.OK, HTTPStatus.ACCEPTED}
    job = queued.json()["id"]
    assert client.get(f"/api/v1/todo-summaries/{job}", headers=reader).status_code == 403
    assert client.get(f"/api/v1/todo-summaries/{job}", headers=manager).status_code == 200


def test_scopes_guard_the_history_route(
    monkeypatch: pytest.MonkeyPatch, issuer: FakeIssuer
) -> None:
    class Override(Provider):
        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return MemoryHistory()

    overrides = [
        with_engine(FakeEngine()),
        with_mongo(FakeMongoClient()),
        with_memory_todos(),
        Override(),
        issuer.provider(),
    ]
    monkeypatch.setattr(
        http, "make_container", lambda config, *extra: make_container(config, *extra, *overrides)
    )
    config = history_settings().model_copy(update={"auth": auth_settings()})
    path = f"/api/v1/todos/{uuid4()}/history"

    with TestClient(http.create_app(config), base_url="http://localhost") as client:
        assert client.get(path).status_code == HTTPStatus.UNAUTHORIZED
        assert client.get(path, headers=bearer(scope="todos:write")).status_code == 403
        assert client.get(path, headers=bearer(scope="todos:read")).status_code == 404


def test_jwks_outage_is_a_503_problem(client: TestClient, issuer: FakeIssuer) -> None:
    issuer.unreachable = True

    response = client.get("/api/v1/todos", headers=bearer())

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.json()["code"] == "UNAVAILABLE"
    assert "WWW-Authenticate" not in response.headers


def test_readiness_reports_the_issuer(client: TestClient, issuer: FakeIssuer) -> None:
    ready = client.get("/ready")

    assert ready.status_code == HTTPStatus.OK
    assert ready.json() == {"status": "ok", "dependencies": {"auth": "ok"}}
    assert REGISTRY.get_sample_value("app_dependency_available", {"dependency": "auth"}) == 1

    issuer.unreachable = True
    down = client.get("/ready")

    assert down.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert down.json() == {"status": "unavailable", "dependencies": {"auth": "unavailable"}}
    assert client.get("/live").status_code == HTTPStatus.OK


def test_cached_keys_keep_tokens_working_during_an_outage(
    client: TestClient, issuer: FakeIssuer
) -> None:
    assert client.get("/api/v1/todos", headers=bearer()).status_code == HTTPStatus.OK
    issuer.unreachable = True

    assert client.get("/ready").status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert client.get("/api/v1/todos", headers=bearer()).status_code == HTTPStatus.OK


def test_rotated_keys_are_served_after_a_refresh(
    monkeypatch: pytest.MonkeyPatch, issuer: FakeIssuer
) -> None:
    config = settings().model_copy(
        update={"auth": auth_settings().model_copy(update={"jwks_unknown_key_interval": 0})}
    )
    issuer.keys = [jwk()]

    with TestClient(app_for(monkeypatch, issuer, config), base_url="http://localhost") as client:
        assert client.get("/api/v1/todos", headers=bearer()).status_code == HTTPStatus.OK
        issuer.keys = [jwk(), jwk("rotated", seed=1)]
        rotated = client.get("/api/v1/todos", headers=bearer(kid="rotated", seed=1))

    assert rotated.status_code == HTTPStatus.OK


async def test_the_jwks_client_is_closed_with_the_container() -> None:
    container = make_container(settings(), *api_providers(settings()))
    jwks_client = await container.get(AsyncClient)
    assert not jwks_client.is_closed

    await container.close()

    assert jwks_client.is_closed


def test_the_provider_requires_the_jwt_settings() -> None:
    with pytest.raises(RuntimeError, match="APP_AUTH__ISSUER"):
        jwt_settings(Settings(environment="test"))
