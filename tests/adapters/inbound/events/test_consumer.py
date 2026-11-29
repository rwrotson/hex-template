import asyncio
from collections.abc import Callable
from typing import Final

import pytest
from opentelemetry import trace
from prometheus_client import REGISTRY
from pydantic import BaseModel

from app.adapters.inbound.events import consumer as consumer_module
from app.adapters.inbound.events.consumer import EventConsumer, EventHandler, Retry
from app.adapters.messaging.transport import Delivery
from app.application.errors import ConflictError, DependencyUnavailableError

NAME: Final[str] = "test-consumer"
TRACEPARENT: Final[str] = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


class RecordingDelivery:
    """Collects how a delivery was settled."""

    def __init__(self, body: bytes = b"{}", headers: dict[str, str] | None = None) -> None:
        self.settled: list[str] = []
        self.delivery = Delivery(body, headers or {}, self._ack, self._release)

    async def _ack(self) -> None:
        self.settled.append("ack")

    async def _release(self) -> None:
        self.settled.append("release")


class RecordingQuarantine:
    """Quarantine double that can fail a number of times first."""

    def __init__(self, failures: int = 0, on_failure: Callable[[], None] = lambda: None) -> None:
        self.kept: list[tuple[bytes, str]] = []
        self._failures = failures
        self._on_failure = on_failure

    async def add(self, raw: bytes, reason: str) -> None:
        """Keep the message or fail like an unreachable database."""
        if self._failures:
            self._failures -= 1
            self._on_failure()
            raise DependencyUnavailableError("PostgreSQL is unavailable")
        self.kept.append((raw, reason))


def failing(*errors: Exception) -> tuple[EventHandler, list[bytes]]:
    """A handler that raises `errors` in turn and then succeeds."""
    pending = list(errors)
    calls: list[bytes] = []

    async def handle(body: bytes) -> None:
        calls.append(body)
        if pending:
            raise pending.pop(0)

    return handle, calls


def consumed(status: str) -> float:
    labels = {"consumer": NAME, "status": status}
    return REGISTRY.get_sample_value("app_events_consumed_total", labels) or 0.0


def make(
    handler: EventHandler,
    quarantine: RecordingQuarantine | None = None,
    stop: asyncio.Event | None = None,
    attempts: int = 3,
) -> EventConsumer:
    return EventConsumer(
        NAME,
        handler,
        quarantine or RecordingQuarantine(),
        stop or asyncio.Event(),
        Retry(attempts, backoff=0),
    )


@pytest.fixture(autouse=True)
def immediate_quarantine_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(consumer_module, "QUARANTINE_RETRY_SECONDS", 0)


async def test_success_is_acknowledged_after_the_handler() -> None:
    handler, calls = failing()
    received = RecordingDelivery(b"event")
    before = consumed("processed")

    await make(handler)(received.delivery)

    assert calls == [b"event"]
    assert received.settled == ["ack"]
    assert consumed("processed") == before + 1


async def test_unavailable_dependency_is_retried_with_backoff() -> None:
    handler, calls = failing(DependencyUnavailableError("down"), DependencyUnavailableError("down"))
    received = RecordingDelivery()

    await make(handler)(received.delivery)

    assert len(calls) == 3
    assert received.settled == ["ack"]


async def test_exhausted_retries_are_quarantined() -> None:
    handler, calls = failing(*[DependencyUnavailableError("down")] * 3)
    quarantine = RecordingQuarantine()
    received = RecordingDelivery(b"event")
    before = consumed("quarantined")

    await make(handler, quarantine)(received.delivery)

    assert len(calls) == 3
    assert quarantine.kept == [(b"event", "DependencyUnavailableError: down")]
    assert received.settled == ["ack"]
    assert consumed("quarantined") == before + 1


class Strict(BaseModel):
    value: int


@pytest.mark.parametrize("make_error", [lambda: ConflictError("other payload"), RuntimeError])
async def test_poison_messages_are_quarantined_without_retry(
    make_error: Callable[[], Exception],
) -> None:
    handler, calls = failing(make_error())
    quarantine = RecordingQuarantine()
    received = RecordingDelivery()

    await make(handler, quarantine)(received.delivery)

    assert len(calls) == 1
    ((_, reason),) = quarantine.kept
    assert reason.startswith(type(make_error()).__name__)
    assert received.settled == ["ack"]


async def test_invalid_payloads_are_quarantined() -> None:
    async def handle(body: bytes) -> None:
        Strict.model_validate_json(body)

    quarantine = RecordingQuarantine()
    received = RecordingDelivery(b'{"value": "x"}')

    await make(handle, quarantine)(received.delivery)

    assert quarantine.kept[0][1].startswith("ValidationError")
    assert received.settled == ["ack"]


async def test_quarantine_outage_is_retried() -> None:
    handler, _ = failing(ConflictError("conflict"))
    quarantine = RecordingQuarantine(failures=2)
    received = RecordingDelivery()

    await make(handler, quarantine)(received.delivery)

    assert len(quarantine.kept) == 1
    assert received.settled == ["ack"]


async def test_stop_during_backoff_releases_the_message() -> None:
    stop = asyncio.Event()

    async def handle(body: bytes) -> None:
        stop.set()
        raise DependencyUnavailableError("down")

    received = RecordingDelivery()
    before = consumed("released")
    slow = EventConsumer(NAME, handle, RecordingQuarantine(), stop, Retry(5, backoff=60))

    await slow(received.delivery)

    assert received.settled == ["release"]
    assert consumed("released") == before + 1


async def test_stopped_consumer_releases_without_handling() -> None:
    stop = asyncio.Event()
    stop.set()
    handler, calls = failing()
    received = RecordingDelivery()

    await make(handler, stop=stop)(received.delivery)

    assert calls == []
    assert received.settled == ["release"]


async def test_stop_during_a_quarantine_outage_releases_the_message() -> None:
    stop = asyncio.Event()
    handler, _ = failing(ConflictError("conflict"))
    quarantine = RecordingQuarantine(failures=1, on_failure=stop.set)
    received = RecordingDelivery()

    await make(handler, quarantine, stop)(received.delivery)

    assert quarantine.kept == []
    assert received.settled == ["release"]


async def test_handler_runs_in_the_producer_trace() -> None:
    trace_ids: list[int] = []

    async def handle(body: bytes) -> None:
        trace_ids.append(trace.get_current_span().get_span_context().trace_id)

    await make(handle)(RecordingDelivery(headers={"traceparent": TRACEPARENT}).delivery)

    assert trace_ids == [int(TRACEPARENT.split("-")[1], 16)]
