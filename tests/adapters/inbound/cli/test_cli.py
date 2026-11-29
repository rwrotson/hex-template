import json
from uuid import uuid4

import pytest
from dishka import Provider, Scope, provide
from pydantic import SecretStr
from typer.testing import CliRunner, Result

from app.adapters.inbound.cli.runtime import ContainerFactory
from app.adapters.inbound.http.errors import ERRORS
from app.adapters.outbound.memory.todos import MemoryTodoStore
from app.application.errors import ApplicationError, DependencyUnavailableError, NotFoundError
from app.application.todos.ports import TodoHistory
from app.application.todos.use_cases import CreateTodo, GetHistory
from app.bootstrap.cli import create_cli
from app.bootstrap.ioc import make_container
from app.config import EventsSettings, MongoDBSettings, PostgresSettings, Settings
from app.domain.errors import DomainError
from tests.fakes import MemoryHistory

runner = CliRunner()
SETTINGS = Settings(environment="test")


def shared_memory(*extra: Provider) -> ContainerFactory:
    """Create containers that share one in-memory store, as one database would."""
    store = MemoryTodoStore()

    class Shared(Provider):
        @provide(scope=Scope.APP)
        def store(self) -> MemoryTodoStore:
            return store

    return lambda: make_container(SETTINGS, Shared(), *extra)


def run(factory: ContainerFactory, *args: object, settings: Settings = SETTINGS) -> Result:
    """Invoke the CLI with a container factory."""
    return runner.invoke(create_cli(settings, factory), [str(arg) for arg in args])


def ok(result: Result) -> dict[str, object]:
    """Return the JSON output of a successful command."""
    assert result.exit_code == 0, result.output
    body: dict[str, object] = json.loads(result.stdout)
    return body


def test_todos_round_trip_through_the_use_cases() -> None:
    factory = shared_memory()
    todo_id = uuid4()

    created = ok(run(factory, "todos", "create", "From CLI", "--id", todo_id, "--description", "d"))
    retried = ok(run(factory, "todos", "create", "From CLI", "--id", todo_id, "--description", "d"))
    shown = ok(run(factory, "todos", "get", todo_id))
    page = ok(run(factory, "todos", "list", "--status", "open"))
    done = ok(run(factory, "todos", "complete", todo_id, "--expected-version", 1))
    empty = ok(run(factory, "todos", "list", "--status", "open"))

    assert (created["id"], created["status"], created["version"]) == (str(todo_id), "open", 1)
    assert created["description"] == "d"
    assert retried == created
    assert shown == created
    assert page["items"] == [created]
    assert (page["offset"], page["limit"], page["has_more"]) == (0, 20, False)
    assert (done["status"], done["version"]) == ("done", 2)
    assert empty["items"] == []


def test_create_generates_an_id_and_lists_paginate() -> None:
    factory = shared_memory()

    ids = [ok(run(factory, "todos", "create", title))["id"] for title in "ab"]
    first = ok(run(factory, "todos", "list", "--limit", 1))
    second = ok(run(factory, "todos", "list", "--offset", 1, "--limit", 1))

    assert len(set(ids)) == 2
    assert [item["id"] for item in first["items"]] == ids[:1]  # type: ignore[attr-defined]
    assert first["has_more"] is True
    assert [item["id"] for item in second["items"]] == ids[1:]  # type: ignore[attr-defined]
    assert second["has_more"] is False


def stderr_code(result: Result) -> str:
    """Return the `CODE` of a failure printed as `CODE: message`."""
    return result.stderr.split(":")[0]


def test_rejected_requests_exit_with_1_and_their_code() -> None:
    factory = shared_memory()
    todo_id = uuid4()
    run(factory, "todos", "create", "Todo", "--id", todo_id)

    cases = {
        "NOT_FOUND": run(factory, "todos", "get", uuid4()),
        "CONFLICT": run(factory, "todos", "create", "Other", "--id", todo_id),
        "INVALID_INPUT": run(factory, "todos", "create", "  "),
    }
    run(factory, "todos", "complete", todo_id, "--expected-version", 1)
    cases["INVALID_STATE"] = run(factory, "todos", "complete", todo_id, "--expected-version", 2)

    for code, result in cases.items():
        assert (result.exit_code, stderr_code(result)) == (1, code)
        assert result.stdout == ""


def test_invalid_usage_is_rejected_by_the_parser() -> None:
    factory = shared_memory()

    assert run(factory, "todos", "list", "--limit", 0).exit_code == 2
    assert run(factory, "todos", "list", "--limit", 101).exit_code == 2
    assert run(factory, "todos", "get", "not-a-uuid").exit_code == 2
    assert run(factory, "todos", "complete", uuid4(), "--expected-version", 0).exit_code == 2


class Failing(Provider):
    """Make creating a todo fail with `error`."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    @provide(scope=Scope.REQUEST)
    def create(self) -> CreateTodo:
        raise self.error


@pytest.mark.parametrize(
    ("error", "exit_code", "code"),
    [
        (DependencyUnavailableError("PostgreSQL is unavailable"), 3, "UNAVAILABLE"),
        (ConnectionRefusedError("refused"), 3, "UNAVAILABLE"),
        (TimeoutError("timed out"), 3, "UNAVAILABLE"),
        (NotFoundError("Gone"), 1, "NOT_FOUND"),
        (RuntimeError("secret internals"), 70, "INTERNAL"),
    ],
)
def test_failures_map_to_exit_codes(error: Exception, exit_code: int, code: str) -> None:
    result = run(lambda: make_container(SETTINGS, Failing(error)), "todos", "create", "Todo")

    assert (result.exit_code, stderr_code(result)) == (exit_code, code)
    assert "secret" not in result.output


def test_unexpected_failures_print_only_a_generic_message() -> None:
    result = run(
        lambda: make_container(SETTINGS, Failing(RuntimeError("secret internals"))),
        "todos",
        "create",
        "Todo",
    )

    assert result.stderr == "INTERNAL: Internal error\n"


def error_types(base: type[Exception]) -> list[type[Exception]]:
    """Return the REST error table entries that derive from `base`."""
    return [error for error in ERRORS if issubclass(error, base)]


@pytest.mark.parametrize("error", error_types(DomainError) + error_types(ApplicationError))
def test_exit_codes_follow_the_rest_error_table(error: type[Exception]) -> None:
    status, code = ERRORS[error]

    result = run(
        lambda: make_container(SETTINGS, Failing(error("Problem"))), "todos", "create", "T"
    )

    assert stderr_code(result) == code
    assert result.exit_code == (3 if status == 503 else 1)


def test_history_is_a_command_only_when_it_is_wired() -> None:
    without = run(shared_memory(), "todos", "--help")
    todo_id = uuid4()
    history = MemoryHistory()

    class Wired(Provider):
        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return history

        get_history = provide(GetHistory, scope=Scope.REQUEST)

    factory = shared_memory(Wired())
    settings = wired_settings()
    with_history = run(factory, "todos", "--help", settings=settings)
    run(factory, "todos", "create", "Todo", "--id", todo_id, settings=settings)

    assert "history" not in without.stdout
    assert "history" in with_history.stdout
    shown = ok(run(factory, "todos", "history", todo_id, settings=settings))
    assert shown["items"] == []
    assert run(factory, "todos", "history", uuid4(), settings=settings).exit_code == 1


def wired_settings() -> Settings:
    """Return settings under which the history is wired."""
    return Settings(
        environment="test",
        postgres=PostgresSettings(dsn=SecretStr("postgresql+psycopg://app:app@127.0.0.1:1/app")),
        events=EventsSettings(),
        mongodb=MongoDBSettings(dsn=SecretStr("mongodb://127.0.0.1:1")),
    )


def test_help_needs_no_services() -> None:
    result = runner.invoke(create_cli(SETTINGS), ["--help"])

    assert result.exit_code == 0
    assert "todos" in result.stdout
    assert "complete" in runner.invoke(create_cli(SETTINGS), ["todos", "--help"]).stdout


def test_a_bare_invocation_shows_help() -> None:
    result = runner.invoke(create_cli(SETTINGS), [])

    assert "Usage" in result.output
