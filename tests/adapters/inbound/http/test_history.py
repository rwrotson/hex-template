from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from dishka import Provider, Scope, provide
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.inbound.http.auth import Authenticator, Principal
from app.application.todos.ports import TodoHistory
from app.bootstrap import http
from app.bootstrap.ioc import make_container
from app.config import AuthSettings, EventsSettings, MongoDBSettings, PostgresSettings, Settings
from app.domain.todos.model import Todo, TodoEvent
from tests.adapters.inbound.http.test_auth import FixedAuthenticator
from tests.bootstrap.fakes import (
    FakeEngine,
    FakeMongoClient,
    with_engine,
    with_memory_todos,
    with_mongo,
)
from tests.fakes import MemoryHistory

PATH = "/api/v1/todos/{}/history"


def history_settings() -> Settings:
    return Settings(
        environment="test",
        auth=AuthSettings(disabled=True),
        postgres=PostgresSettings(dsn=SecretStr("postgresql+psycopg://app:app@127.0.0.1:1/app")),
        events=EventsSettings(),
        mongodb=MongoDBSettings(dsn=SecretStr("mongodb://127.0.0.1:1")),
    )


def history_app(
    monkeypatch: pytest.MonkeyPatch,
    history: MemoryHistory,
    authenticator: FixedAuthenticator | None = None,
) -> FastAPI:
    """Create an application with the history routes over in-memory todos and history."""

    class Override(Provider):
        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return history

    class Authentication(Provider):
        @provide(scope=Scope.APP)
        def authenticator(self) -> Authenticator:
            assert authenticator is not None
            return authenticator

    overrides = [
        with_engine(FakeEngine()),
        with_mongo(FakeMongoClient()),
        with_memory_todos(),
        Override(),
        *([Authentication()] if authenticator else []),
    ]
    monkeypatch.setattr(
        http,
        "make_container",
        lambda settings: make_container(settings, *overrides),
    )
    return http.create_app(history_settings())


@pytest.fixture
def history() -> MemoryHistory:
    return MemoryHistory()


@pytest.fixture
def history_client(monkeypatch: pytest.MonkeyPatch, history: MemoryHistory) -> Iterator[TestClient]:
    with TestClient(history_app(monkeypatch, history), base_url="http://localhost") as client:
        yield client


def create(client: TestClient) -> UUID:
    todo_id = uuid4()
    assert client.post("/api/v1/todos", json={"id": str(todo_id), "title": "T"}).status_code == 201
    return todo_id


async def test_history_lists_recorded_events_newest_first(
    history_client: TestClient,
    history: MemoryHistory,
) -> None:
    todo_id = create(history_client)
    assert history_client.get(PATH.format(todo_id)).json()["items"] == []

    todo = Todo.create(todo_id, "T", None, datetime.now(UTC))
    created = TodoEvent.of(todo, "todo.created")
    completed = TodoEvent.of(todo.complete(datetime.now(UTC)), "todo.completed")
    await history.add(created)
    await history.add(completed)
    page = history_client.get(PATH.format(todo_id), params={"limit": 1}).json()

    assert page["has_more"] is True
    (item,) = page["items"]
    assert item["event_id"] == str(completed.event_id)
    assert (item["version"], item["type"], item["status"]) == (2, "todo.completed", "done")


def test_history_of_a_missing_todo_is_404(history_client: TestClient) -> None:
    response = history_client.get(PATH.format(uuid4()))

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_history_requires_the_read_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FixedAuthenticator(Principal("writer", frozenset({"todos:write"})))
    app = history_app(monkeypatch, MemoryHistory(), authenticator)

    with TestClient(app, base_url="http://localhost") as client:
        response = client.get(PATH.format(uuid4()))

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_history_route_exists_only_with_mongodb_and_events(
    monkeypatch: pytest.MonkeyPatch,
    local_settings: Settings,
) -> None:
    configured = history_app(monkeypatch, MemoryHistory())

    route = "/api/v1/todos/{todo_id}/history"

    assert route in configured.openapi()["paths"]
    assert route not in http.create_app(local_settings).openapi()["paths"]
