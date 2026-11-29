import asyncio
import os
import runpy
import signal
import warnings
from collections.abc import Awaitable, Callable, Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from dishka import Provider, Scope, provide
from pydantic import SecretStr

from app.adapters.messaging.transport import Delivery
from app.adapters.outbound.sql.outbox import BATCH_SIZE, Outbox, SQLQuarantine
from app.adapters.wire.todos import TodoEventData
from app.application.errors import DependencyUnavailableError
from app.application.todos.ports import TodoHistory
from app.bootstrap import workers
from app.bootstrap.readiness import DependencyCheck, Readiness
from app.bootstrap.workers import Command, parse_args
from app.config import EventsSettings, MongoDBSettings, PostgresSettings, Settings
from app.domain.todos.model import Todo, TodoEvent
from tests.bootstrap.fakes import (
    FakeEngine,
    FakeMongoClient,
    FakeTransport,
    with_engine,
    with_memory_todos,
    with_mongo,
    with_transport,
)
from tests.fakes import MemoryHistory

DSN = "postgresql+psycopg://app:secret@127.0.0.1:1/app"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
EVENT_ID = UUID("6f0c3b9e-2f4b-4c1e-9d8a-0a4e7c2b1d3f")


def configured(*, mongodb: bool = False) -> Settings:
    """Settings for event workers; no server is reachable."""
    return Settings(
        environment="test",
        postgres=PostgresSettings(dsn=SecretStr(DSN)),
        events=EventsSettings(),
        mongodb=MongoDBSettings(dsn=SecretStr("mongodb://127.0.0.1:1")) if mongodb else None,
    )


class FakeOutbox:
    """Outbox double for the relay and retry-event commands."""

    def __init__(self, retried: bool = True) -> None:
        self.retried: list[UUID] = []
        self._result = retried

    async def retry(self, event_id: UUID) -> bool:
        """Record a retry."""
        self.retried.append(event_id)
        return self._result


class FakeQuarantine:
    """Quarantine double."""

    def __init__(self) -> None:
        self.kept: list[bytes] = []

    async def add(self, raw: bytes, reason: str) -> None:
        """Keep a body."""
        self.kept.append(raw)


def with_stores(outbox: FakeOutbox | None = None) -> Provider:
    """Replace the outbox and quarantine of the worker container."""

    class Stores(Provider):
        @provide(scope=Scope.APP)
        def outbox(self) -> Outbox:
            return cast("Outbox", outbox or FakeOutbox())

        @provide(scope=Scope.APP)
        def quarantine(self) -> SQLQuarantine:
            return cast("SQLQuarantine", FakeQuarantine())

    return Stores()


def with_history(history: TodoHistory) -> Provider:
    """Replace the todo history."""

    class History(Provider):
        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return history

    return History()


@pytest.mark.parametrize(
    ("argv", "command"),
    [
        (["relay"], Command("relay")),
        (["history", "--metrics-port", "9101"], Command("history", metrics_port=9101)),
        (["retry-event", str(EVENT_ID)], Command("retry-event", EVENT_ID)),
    ],
)
def test_command_line_selects_a_role(argv: list[str], command: Command) -> None:
    assert parse_args(argv) == command


@pytest.mark.parametrize(
    "argv",
    [["retry-event"], ["relay", str(EVENT_ID)], ["unknown"], ["retry-event", "x"]],
)
def test_invalid_command_lines_exit_with_usage(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        parse_args(argv)

    assert raised.value.code == 2


async def test_readiness_file_follows_the_checks(tmp_path: Path) -> None:
    ready_file = tmp_path / "ready"
    stop = asyncio.Event()
    seen: list[bool] = []
    healthy = [False, True]

    async def probe() -> None:
        seen.append(ready_file.exists())
        if len(seen) == 3:
            stop.set()
        if not healthy[min(len(seen) - 1, 1)]:
            raise ConnectionError

    readiness = Readiness([DependencyCheck("dep", probe)], timeout=1, cache_ttl=0)

    await workers.readiness_loop(stop, readiness, ready_file, interval=0)

    assert seen == [False, False, True]
    assert not ready_file.exists()
    readiness.close()


async def test_transport_start_is_retried_until_the_broker_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workers, "START_RETRY_SECONDS", 0)
    transport = FakeTransport(start_failures=2)

    assert await workers.start(transport, asyncio.Event()) is True
    assert transport.calls == ["start"] * 3


async def test_transport_start_gives_up_when_stopped() -> None:
    stop = asyncio.Event()
    stop.set()

    assert await workers.start(FakeTransport(), stop) is False


async def test_relay_loop_publishes_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workers, "POLL_SECONDS", 0)
    stop = asyncio.Event()
    batches: list[int] = []
    results: list[int | Exception] = [DependencyUnavailableError("down"), BATCH_SIZE, 0]

    async def relay(outbox: object, transport: object) -> int:
        result = results.pop(0)
        if not results:
            stop.set()
        if isinstance(result, Exception):
            raise result
        batches.append(result)
        return result

    monkeypatch.setattr(workers, "relay", relay)
    transport = FakeTransport()

    await workers.relay_loop(cast("Outbox", FakeOutbox()), transport, stop)

    assert batches == [BATCH_SIZE, 0]
    assert transport.calls == ["start"]


async def test_relay_loop_ends_if_stopped_before_the_broker_starts() -> None:
    stop = asyncio.Event()
    stop.set()

    await workers.relay_loop(cast("Outbox", FakeOutbox()), FakeTransport(), stop)


async def run_until_reported(
    serve: Coroutine[object, object, None],
    transport: FakeTransport,
    stop: asyncio.Event,
    then: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Run a worker until its readiness loop has reported once, then stop it."""
    task = asyncio.create_task(serve)
    await asyncio.wait_for(transport.pinged.wait(), 5)
    if then is not None:
        await then()
    stop.set()
    await task


async def test_relay_serves_with_a_readiness_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def relay(outbox: object, transport: object) -> int:
        return 0

    monkeypatch.setattr(workers, "relay", relay)
    ready_file = tmp_path / "ready"
    transport, stop = FakeTransport(), asyncio.Event()
    serve = workers.serve(
        configured(),
        "relay",
        stop,
        with_engine(FakeEngine()),
        with_transport(transport),
        with_stores(),
        ready_file=ready_file,
        interval=0,
    )

    async def ready() -> None:
        assert ready_file.exists()

    await run_until_reported(serve, transport, stop, ready)

    assert transport.calls == ["start", "stop"]
    assert not ready_file.exists()


async def test_history_consumer_records_events_and_acks(tmp_path: Path) -> None:
    history = MemoryHistory()
    transport, stop = FakeTransport(), asyncio.Event()
    serve = workers.serve(
        configured(mongodb=True),
        "history",
        stop,
        with_engine(FakeEngine()),
        with_mongo(FakeMongoClient()),
        with_memory_todos(),
        with_transport(transport),
        with_stores(),
        with_history(history),
        ready_file=tmp_path / "ready",
        interval=0,
    )
    event = TodoEvent.of(Todo.create(uuid4(), "Todo", None, NOW), "todo.created")
    settled: list[str] = []

    async def ack() -> None:
        settled.append("ack")

    async def release() -> None:
        settled.append("release")

    async def deliver() -> None:
        (handler,) = transport.handlers.values()
        body = TodoEventData.from_domain(event).model_dump_json().encode()
        await handler(Delivery(body, {}, ack, release))

    await run_until_reported(serve, transport, stop, deliver)

    assert list(transport.handlers) == ["app.todo-history"]
    assert history.events == [event]
    assert settled == ["ack"]


async def test_consumer_without_its_component_exits(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="mongodb"):
        await workers.serve(
            configured(),
            "history",
            asyncio.Event(),
            with_engine(FakeEngine()),
            with_transport(FakeTransport()),
            ready_file=tmp_path / "ready",
        )


@pytest.mark.parametrize("found", [True, False])
async def test_retry_event_resets_a_failed_event(found: bool) -> None:
    outbox = FakeOutbox(retried=found)
    event_id = uuid4()

    assert await workers.retry_event(configured(), event_id, with_stores(outbox)) is found
    assert outbox.retried == [event_id]


async def test_signals_stop_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[bool] = []

    async def serve(settings: Settings, role: str, stop: asyncio.Event) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(stop.wait(), 5)
        stopped.append(stop.is_set())

    monkeypatch.setattr(workers, "serve", serve)

    await workers.run(configured(), "relay")

    assert stopped == [True]


@pytest.fixture
def worker_environment(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setenv("APP_POSTGRES__DSN", DSN)
    monkeypatch.setenv("APP_EVENTS__TRANSPORT", "kafka")
    start = MagicMock(return_value=(MagicMock(), None))
    monkeypatch.setattr(workers, "start_http_server", start)
    monkeypatch.setattr(workers, "configure_logging", MagicMock())
    return start


def test_main_runs_a_role_with_metrics_and_tracing(
    monkeypatch: pytest.MonkeyPatch,
    worker_environment: MagicMock,
) -> None:
    roles: list[str] = []
    provider = MagicMock()

    async def run(settings: Settings, role: str) -> None:
        roles.append(role)

    monkeypatch.setattr(workers, "run", run)
    monkeypatch.setattr(workers, "configure_tracing", MagicMock(return_value=provider))

    workers.main(["relay"])

    assert roles == ["relay"]
    server = worker_environment.return_value[0]
    worker_environment.assert_called_once_with(workers.METRICS_PORT)
    server.shutdown.assert_called_once_with()
    server.server_close.assert_called_once_with()
    provider.shutdown.assert_called_once_with()


@pytest.mark.parametrize("found", [True, False])
def test_main_retries_an_event_without_a_metrics_server(
    monkeypatch: pytest.MonkeyPatch,
    worker_environment: MagicMock,
    found: bool,
) -> None:
    async def retry_event(settings: Settings, event_id: UUID) -> bool:
        return found

    monkeypatch.setattr(workers, "retry_event", retry_event)
    event_id = uuid4()

    if found:
        workers.main(["retry-event", str(event_id)])
    else:
        with pytest.raises(SystemExit, match=str(event_id)):
            workers.main(["retry-event", str(event_id)])

    worker_environment.assert_not_called()


def test_main_requires_the_events_component() -> None:
    with pytest.raises(SystemExit, match="APP_EVENTS"):
        workers.main(["relay"])


def test_module_runs_as_a_script(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["workers", "--help"])

    with warnings.catch_warnings():
        # runpy warns because the test session already imported the module.
        warnings.simplefilter("ignore", RuntimeWarning)
        with pytest.raises(SystemExit) as raised:
            runpy.run_module("app.bootstrap.workers", run_name="__main__")

    assert raised.value.code == 0
