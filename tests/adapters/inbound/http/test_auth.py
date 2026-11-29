import pytest
from dishka import Provider, Scope, provide
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.http.auth import (
    Authenticator,
    ForbiddenError,
    LocalAuthenticator,
    Principal,
    RejectingAuthenticator,
    UnauthenticatedError,
)
from app.bootstrap import http
from app.bootstrap.ioc import make_container
from app.config import Settings

ROUTES = [
    ("GET", "/api/v1/todos"),
    ("POST", "/api/v1/todos"),
    ("POST", "/api/v1/todo-summaries"),
]


class FixedAuthenticator:
    """Authenticate every request as one principal."""

    def __init__(self, principal: Principal) -> None:
        self.principal = principal
        self.tokens: list[str | None] = []

    async def authenticate(self, token: str | None) -> Principal:
        """Record the token and return the fixed principal."""
        self.tokens.append(token)
        return self.principal


def app_with(monkeypatch: pytest.MonkeyPatch, authenticator: FixedAuthenticator) -> FastAPI:
    """Create an application whose container authenticates with `authenticator`."""

    class Override(Provider):
        @provide(scope=Scope.APP)
        def authenticator(self) -> Authenticator:
            return authenticator

    monkeypatch.setattr(
        http, "make_container", lambda settings: make_container(settings, Override())
    )
    return http.create_app(Settings(environment="test"))


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_requests_fail_closed_by_default(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, path, json={})

    assert response.status_code == 401
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_missing_scope_is_forbidden(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FixedAuthenticator(Principal("reader", frozenset({"todos:read"})))

    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        listed = client.get("/api/v1/todos", headers={"Authorization": "Bearer token"})
        created = client.post(
            "/api/v1/todos", json={"id": "00000000-0000-0000-0000-000000000001", "title": "x"}
        )

    assert listed.status_code == 200
    assert created.status_code == 403
    assert created.json()["code"] == "FORBIDDEN"
    assert authenticator.tokens == ["token", None]


def test_principal_requires_scopes() -> None:
    reader = Principal("reader", frozenset({"todos:read"}))

    assert reader.require("todos:read") is reader
    with pytest.raises(ForbiddenError):
        reader.require("todos:write")
    assert Principal("root", frozenset(), unrestricted=True).require("anything").subject == "root"


async def test_authenticators() -> None:
    with pytest.raises(UnauthenticatedError):
        await RejectingAuthenticator().authenticate("token")

    principal = await LocalAuthenticator().authenticate(None)

    assert principal.subject == "local"
    assert principal.require("todos:write") is principal
