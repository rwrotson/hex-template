from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from dishka import Provider, Scope, provide
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.http.auth import Authenticator, Principal
from app.application.errors import DependencyUnavailableError
from app.application.todos.ports import TodoHistory
from app.bootstrap import http
from app.bootstrap.ioc import make_container
from app.config import AuthSettings, GraphQLSettings, Settings
from app.domain.todos.model import Todo, TodoEvent
from tests.adapters.inbound.http.test_auth import FixedAuthenticator
from tests.adapters.inbound.http.test_history import history_settings
from tests.bootstrap.fakes import (
    FakeEngine,
    FakeMongoClient,
    with_engine,
    with_memory_todos,
    with_mongo,
)
from tests.fakes import MemoryHistory

CREATE = (
    "mutation($id: UUID!, $title: String!) { createTodo(id: $id, title: $title) { id version } }"
)
COMPLETE = (
    "mutation($id: UUID!, $version: Int!) {"
    " completeTodo(id: $id, expectedVersion: $version) { status version } }"
)
READ_SCOPES = frozenset({"todos:read"})
ALL_SCOPES = frozenset({"todos:read", "todos:write"})


class FailingAuthenticator:
    """Fail every authentication with one error."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def authenticate(self, token: str | None) -> Principal:
        """Raise the configured error."""
        raise self.error


def enabled(**overrides: object) -> Settings:
    """Create test settings with GraphQL on and local authentication."""
    return Settings(
        environment="test",
        auth=AuthSettings(disabled=True),
        graphql=GraphQLSettings(enabled=True, **overrides),  # type: ignore[arg-type]
    )


def app_with(
    monkeypatch: pytest.MonkeyPatch,
    authenticator: FixedAuthenticator | FailingAuthenticator,
) -> FastAPI:
    """Create a GraphQL application that authenticates with `authenticator`."""

    class Override(Provider):
        @provide(scope=Scope.APP)
        def authenticator(self) -> Authenticator:
            return authenticator

    monkeypatch.setattr(
        http, "make_container", lambda settings: make_container(settings, Override())
    )
    return http.create_app(Settings(environment="test", graphql=GraphQLSettings(enabled=True)))


def run(client: TestClient, query: str, **variables: object) -> dict[str, Any]:
    """Post one GraphQL operation and return the response body."""
    response = client.post("/graphql", json={"query": query, "variables": variables})
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def code(body: dict[str, Any]) -> str:
    """Return the `code` of the first error."""
    return str(body["errors"][0]["extensions"]["code"])


def create(client: TestClient, title: str = "Todo") -> str:
    """Create a todo through GraphQL and return its ID."""
    todo_id = str(uuid4())
    body = run(client, CREATE, id=todo_id, title=title)
    assert "errors" not in body
    return todo_id


def test_create_is_idempotent_and_conflicting_content_is_rejected() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        todo_id = str(uuid4())

        created = run(client, CREATE, id=todo_id, title="Todo")
        retried = run(client, CREATE, id=todo_id, title="Todo")
        conflict = run(client, CREATE, id=todo_id, title="Other")

    assert created["data"]["createTodo"] == {"id": todo_id, "version": 1}
    assert retried == created
    assert code(conflict) == "CONFLICT"


def test_create_reports_invalid_titles_with_the_rest_code() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        body = run(client, CREATE, id=str(uuid4()), title="  ")

    assert code(body) == "INVALID_INPUT"
    assert body["errors"][0]["path"] == ["createTodo"]


def test_complete_requires_the_current_version() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        todo_id = create(client)

        stale = run(client, COMPLETE, id=todo_id, version=2)
        zero = run(client, COMPLETE, id=todo_id, version=0)
        done = run(client, COMPLETE, id=todo_id, version=1)
        again = run(client, COMPLETE, id=todo_id, version=2)
        missing = run(client, COMPLETE, id=str(uuid4()), version=1)

    assert code(stale) == "CONFLICT"
    assert code(zero) == "INVALID_INPUT"
    assert done["data"]["completeTodo"] == {"status": "DONE", "version": 2}
    assert code(again) == "INVALID_STATE"
    assert code(missing) == "NOT_FOUND"


def test_queries_read_one_todo_and_pages() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        first, second, third = (create(client, title) for title in "abc")
        run(client, COMPLETE, id=second, version=1)

        single = run(
            client,
            "query($id: UUID!) { todo(id: $id) { title description status createdAt } }",
            id=first,
        )
        page = run(client, "{ todos(limit: 2) { items { title } offset limit hasMore } }")
        last = run(client, "{ todos(offset: 2, limit: 2) { items { id } hasMore } }")
        done = run(client, "{ todos(status: DONE) { items { id status } } }")
        missing = run(client, "query($id: UUID!) { todo(id: $id) { id } }", id=str(uuid4()))
        too_many = run(client, "{ todos(limit: 101) { hasMore } }")

    assert single["data"]["todo"]["title"] == "a"
    assert single["data"]["todo"]["description"] is None
    assert single["data"]["todo"]["status"] == "OPEN"
    assert page["data"]["todos"] == {
        "items": [{"title": "a"}, {"title": "b"}],
        "offset": 0,
        "limit": 2,
        "hasMore": True,
    }
    assert last["data"]["todos"] == {"items": [{"id": third}], "hasMore": False}
    assert done["data"]["todos"]["items"] == [{"id": second, "status": "DONE"}]
    assert code(missing) == "NOT_FOUND"
    assert code(too_many) == "INVALID_INPUT"


def test_malformed_operations_are_invalid_input() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        unknown_field = run(client, "{ nothing }")
        bad_variable = run(client, "query($id: UUID!) { todo(id: $id) { id } }", id="not-a-uuid")

    assert code(unknown_field) == "INVALID_INPUT"
    assert code(bad_variable) == "INVALID_INPUT"


def test_depth_is_limited() -> None:
    query = "{ todos { items { id } } }"
    with TestClient(http.create_app(enabled(max_depth=1)), base_url="http://localhost") as client:
        rejected = run(client, query)
    with TestClient(http.create_app(enabled(max_depth=2)), base_url="http://localhost") as client:
        accepted = run(client, query)

    assert code(rejected) == "INVALID_INPUT"
    assert "errors" not in accepted


def test_the_endpoint_is_absent_unless_enabled(local_client: TestClient) -> None:
    assert local_client.post("/graphql", json={"query": "{ __typename }"}).status_code == 404
    assert local_client.get("/graphql").status_code == 404


def test_only_post_runs_operations_and_batches_are_rejected() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        via_get = client.get("/graphql", params={"query": "{ todos { hasMore } }"})
        batch = client.post("/graphql", json=[{"query": "{ __typename }"}])
        subscription = client.post(
            "/graphql", json={"query": "subscription { todos { hasMore } }"}
        ).json()

    assert via_get.status_code != 200
    assert batch.status_code == 400
    assert code(subscription) == "INVALID_INPUT"


@pytest.mark.parametrize(("docs", "status"), [(True, 200), (False, 404)])
def test_graphiql_follows_docs_enabled(docs: bool, status: int) -> None:
    settings = enabled().model_copy(update={"docs_enabled": docs})
    with TestClient(http.create_app(settings), base_url="http://localhost") as client:
        response = client.get("/graphql", headers={"Accept": "text/html"})

    assert response.status_code == status


def test_requests_fail_closed_without_an_identity_provider() -> None:
    settings = Settings(environment="test", graphql=GraphQLSettings(enabled=True))
    with TestClient(http.create_app(settings), base_url="http://localhost") as client:
        body = run(client, "{ todos { hasMore } }")
        introspection = run(client, "{ __typename }")

    assert code(body) == "UNAUTHENTICATED"
    assert introspection["data"] == {"__typename": "Query"}


def test_scopes_are_required_as_in_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FixedAuthenticator(Principal("reader", READ_SCOPES))
    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        write = run(client, CREATE, id=str(uuid4()), title="Todo")
        read = run(client, "{ todos { hasMore } }")

    assert code(write) == "FORBIDDEN"
    assert "errors" not in read


def test_a_principal_with_both_scopes_may_write(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FixedAuthenticator(Principal("writer", ALL_SCOPES))
    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        body = run(client, CREATE, id=str(uuid4()), title="Todo")

    assert body["data"]["createTodo"]["version"] == 1


@pytest.mark.parametrize(
    ("header", "token"),
    [
        ("Bearer abc", "abc"),
        ("bearer  abc ", "abc"),
        ("Bearer ", None),
        ("Basic abc", None),
        (None, None),
    ],
)
def test_the_bearer_token_reaches_the_authenticator(
    monkeypatch: pytest.MonkeyPatch, header: str | None, token: str | None
) -> None:
    authenticator = FixedAuthenticator(Principal("reader", READ_SCOPES))
    headers = {} if header is None else {"Authorization": header}
    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        client.post("/graphql", json={"query": "{ todos { hasMore } }"}, headers=headers)

    assert authenticator.tokens == [token]


def test_dependency_outages_are_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FailingAuthenticator(DependencyUnavailableError("Identity provider is down"))
    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        body = run(client, "{ todos { hasMore } }")

    assert code(body) == "UNAVAILABLE"
    assert body["errors"][0]["message"] == "Identity provider is down"


def test_unexpected_failures_are_generic(monkeypatch: pytest.MonkeyPatch) -> None:
    authenticator = FailingAuthenticator(RuntimeError("secret internals"))
    with TestClient(app_with(monkeypatch, authenticator), base_url="http://localhost") as client:
        body = run(client, "{ todos { hasMore } }")

    assert code(body) == "INTERNAL"
    assert body["errors"][0]["message"] == "Internal server error"
    assert "secret" not in str(body)


def history_client(monkeypatch: pytest.MonkeyPatch, history: MemoryHistory) -> TestClient:
    """Create a client of an application with the history wired over in-memory todos."""

    class Override(Provider):
        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return history

    overrides = [
        with_engine(FakeEngine()),
        with_mongo(FakeMongoClient()),
        with_memory_todos(),
        Override(),
    ]
    monkeypatch.setattr(
        http, "make_container", lambda settings: make_container(settings, *overrides)
    )
    settings = history_settings().model_copy(update={"graphql": GraphQLSettings(enabled=True)})
    return TestClient(http.create_app(settings), base_url="http://localhost")


def test_history_is_queryable_when_it_is_wired(monkeypatch: pytest.MonkeyPatch) -> None:
    history = MemoryHistory()
    query = (
        "query($id: UUID!, $limit: Int!) { todoHistory(id: $id, limit: $limit) {"
        " items { version type status todoId } hasMore } }"
    )
    with history_client(monkeypatch, history) as client:
        todo_id = create(client)
        todo = Todo.create(UUID(todo_id), "Todo", None, datetime.now(UTC))
        history.events.append(TodoEvent.of(todo, "todo.created"))
        history.events.append(TodoEvent.of(todo.complete(datetime.now(UTC)), "todo.completed"))

        page = run(client, query, id=todo_id, limit=1)
        missing = run(client, query, id=str(uuid4()), limit=1)

    items = page["data"]["todoHistory"]["items"]
    assert [item["version"] for item in items] == [2]
    assert items[0]["todoId"] == todo_id
    assert page["data"]["todoHistory"]["hasMore"] is True
    assert code(missing) == "NOT_FOUND"


def test_history_is_absent_when_it_is_not_wired() -> None:
    with TestClient(http.create_app(enabled()), base_url="http://localhost") as client:
        body = run(client, f'{{ todoHistory(id: "{uuid4()}") {{ hasMore }} }}')

    assert code(body) == "INVALID_INPUT"
