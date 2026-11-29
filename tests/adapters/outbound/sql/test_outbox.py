import asyncio
import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, cast
from uuid import UUID, uuid4

import pytest
from prometheus_client import REGISTRY
from sqlalchemy import ClauseElement
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.messaging.transport import Transport
from app.adapters.outbound.sql.outbox import (
    LEASE,
    ClaimedEvent,
    Outbox,
    OutboxRow,
    OutboxState,
    OutboxStats,
    SQLQuarantine,
    deliver,
    relay,
)
from app.application.errors import DependencyUnavailableError
from tests.adapters.outbound.sql.fakes import FakeSession, FakeSessions

DIALECT: Final = create_async_engine("postgresql+psycopg://").dialect
NOW: Final[datetime] = datetime(2026, 1, 1, tzinfo=UTC)
TRACEPARENT: Final[str] = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def sql(statement: ClauseElement) -> str:
    """Render a statement for PostgreSQL with literal-free parameters."""
    return str(statement.compile(dialect=DIALECT))


def params(statement: ClauseElement) -> Mapping[str, object]:
    """Return the bound parameters of a statement."""
    values: Mapping[str, object] = statement.compile(dialect=DIALECT).params
    return values


def sessions(
    session: FakeSession, error: Exception | None = None
) -> async_sessionmaker[AsyncSession]:
    """Wrap a recording session as a session factory."""
    return cast("async_sessionmaker[AsyncSession]", FakeSessions(session, error))


def outbox(session: FakeSession, *, max_attempts: int = 3) -> Outbox:
    """Build an outbox over a recording session."""
    return Outbox(sessions(session), max_attempts=max_attempts)


def pending_row(attempts: int = 0) -> OutboxRow:
    """Build a pending outbox row."""
    return OutboxRow(
        id=uuid4(),
        key="todo-1",
        payload={"type": "todo.created"},
        state="pending",
        attempts=attempts,
        created_at=NOW,
        trace_context={"traceparent": TRACEPARENT},
        available_at=NOW,
    )


def claim_of(row: OutboxRow) -> ClaimedEvent:
    """Build a claim of a row."""
    return ClaimedEvent(row.id, uuid4(), row.attempts, row.key, row.payload, row.trace_context)


async def test_claim_leases_due_rows_and_skips_locked_ones() -> None:
    first, second = pending_row(), pending_row(attempts=2)
    session = FakeSession([NOW], [first, second])

    claims = await outbox(session).claim()

    assert [claim.id for claim in claims] == [first.id, second.id]
    assert [claim.attempts for claim in claims] == [0, 2]
    assert claims[0].payload == {"type": "todo.created"}
    assert claims[0].trace_context == {"traceparent": TRACEPARENT}
    assert first.lease_until == NOW + LEASE
    assert first.lease_token == claims[0].token
    assert second.lease_token == claims[1].token != claims[0].token
    query = sql(session.statements[1])
    assert "FOR UPDATE SKIP LOCKED" in query
    assert "outbox.lease_until IS NULL OR outbox.lease_until <=" in query
    assert session.calls == ["begin", "commit"]


@pytest.mark.parametrize(
    ("attempts", "error", "state"),
    [(0, None, "delivered"), (0, "ConnectionError", "pending"), (2, "ConnectionError", "failed")],
)
async def test_finish_records_the_result_for_the_lease_holder(
    attempts: int,
    error: str | None,
    state: OutboxState,
) -> None:
    session = FakeSession()
    claim = claim_of(pending_row(attempts))

    assert await outbox(session).finish(claim, error) == state

    (statement,) = session.statements
    values = params(statement)
    assert values["state"] == state
    assert values["attempts"] == attempts + 1
    assert values["last_error"] == error
    assert values["now_1"] == timedelta(seconds=2 ** (attempts + 1))
    assert "outbox.lease_token = %(lease_token_1)s" in sql(statement)
    assert values["lease_token_1"] == claim.token


async def test_finish_caps_the_backoff() -> None:
    session = FakeSession()

    await Outbox(sessions(session), max_attempts=100).finish(claim_of(pending_row(20)), "Error")

    assert params(session.statements[0])["now_1"] == timedelta(seconds=300)


async def test_retry_resets_only_failed_events() -> None:
    event_id = uuid4()
    session = FakeSession([event_id], [])

    assert await outbox(session).retry(event_id) is True
    assert await outbox(session).retry(event_id) is False
    statement = session.statements[0]
    assert params(statement)["state_1"] == "failed"
    assert params(statement)["attempts"] == 0


@pytest.mark.parametrize(("age", "expected"), [(12.5, 12.5), (None, 0.0), (-1.0, 0.0)])
async def test_stats_count_pending_and_failed_events(age: float | None, expected: float) -> None:
    session = FakeSession([(3, 1, age)])

    assert await outbox(session).stats() == OutboxStats(3, 1, expected)
    assert "count(*) FILTER (WHERE outbox.state = " in sql(session.statements[0])


async def test_database_failures_mean_unavailable() -> None:
    failing = Outbox(
        sessions(FakeSession(), OperationalError("SELECT", {}, OSError())), max_attempts=3
    )

    with pytest.raises(DependencyUnavailableError, match="OperationalError"):
        await failing.claim()
    with pytest.raises(DependencyUnavailableError):
        await failing.retry(uuid4())
    with pytest.raises(DependencyUnavailableError):
        await SQLQuarantine(sessions(FakeSession(), ConnectionRefusedError())).add(b"x", "bad")


async def test_quarantine_keeps_each_body_once() -> None:
    session = FakeSession()

    await SQLQuarantine(sessions(session)).add(b"\xffbody", "ValidationError: " + "x" * 3000)

    (statement,) = session.statements
    values = params(statement)
    assert values["id"] == hashlib.sha256(b"\xffbody").hexdigest()
    assert values["payload"] == "�body"
    assert len(str(values["reason"])) == 2000
    assert "ON CONFLICT (id) DO NOTHING" in sql(statement)


class RecordingTransport:
    """Transport double that records publications and can fail them."""

    def __init__(self, error: Exception | None = None) -> None:
        self.published: list[tuple[bytes, str, str, dict[str, str]]] = []
        self._error = error

    async def publish(
        self,
        payload: bytes,
        *,
        key: str,
        message_id: str,
        headers: Mapping[str, str],
    ) -> None:
        """Record a publication or fail."""
        if self._error is not None:
            raise self._error
        self.published.append((payload, key, message_id, dict(headers)))


class RecordingOutbox:
    """Outbox double that serves claims and records finished ones."""

    def __init__(self, *claims: ClaimedEvent, fail_finish: BaseException | None = None) -> None:
        self.claims = list(claims)
        self.finished: list[tuple[UUID, str | None]] = []
        self._fail_finish = fail_finish

    async def claim(self) -> list[ClaimedEvent]:
        """Return the scripted claims once."""
        claims, self.claims = self.claims, []
        return claims

    async def finish(self, claim: ClaimedEvent, error: str | None) -> OutboxState:
        """Record the result."""
        if self._fail_finish is not None:
            raise self._fail_finish
        self.finished.append((claim.id, error))
        return "delivered" if error is None else "failed"

    async def stats(self) -> OutboxStats:
        """Report a fixed backlog."""
        return OutboxStats(4, 2, 7.0)


def as_outbox(fake: RecordingOutbox) -> Outbox:
    return cast("Outbox", fake)


def as_transport(fake: RecordingTransport) -> Transport:
    return cast("Transport", fake)


def publications(status: str) -> float:
    return REGISTRY.get_sample_value("app_outbox_publications_total", {"status": status}) or 0.0


async def test_deliver_publishes_in_the_staged_trace_and_records_success() -> None:
    claim = claim_of(pending_row())
    store, transport = RecordingOutbox(), RecordingTransport()
    before = publications("delivered")

    assert await deliver(as_outbox(store), as_transport(transport), claim) is True

    ((payload, key, message_id, headers),) = transport.published
    assert payload == b'{"type": "todo.created"}'
    assert (key, message_id) == ("todo-1", str(claim.id))
    assert headers["content-type"] == "application/json"
    assert headers["traceparent"].split("-")[1] == TRACEPARENT.split("-")[1]
    assert store.finished == [(claim.id, None)]
    assert publications("delivered") == before + 1


async def test_deliver_records_a_failed_publication() -> None:
    claim = claim_of(pending_row())
    store = RecordingOutbox()
    before = publications("failed")

    delivered = await deliver(
        as_outbox(store),
        as_transport(RecordingTransport(ConnectionError("down"))),
        claim,
    )

    assert delivered is False
    assert store.finished == [(claim.id, "ConnectionError")]
    assert publications("failed") == before + 1


async def test_relay_delivers_a_batch_and_samples_the_gauges() -> None:
    claims = [claim_of(pending_row()), claim_of(pending_row())]
    store, transport = RecordingOutbox(*claims), RecordingTransport()

    assert await relay(as_outbox(store), as_transport(transport)) == 2

    assert len(transport.published) == 2
    assert REGISTRY.get_sample_value("app_outbox_pending") == 4
    assert REGISTRY.get_sample_value("app_outbox_failed") == 2
    assert REGISTRY.get_sample_value("app_outbox_oldest_pending_seconds") == 7.0


async def test_relay_survives_a_failed_completion() -> None:
    store = RecordingOutbox(
        claim_of(pending_row()),
        fail_finish=DependencyUnavailableError("PostgreSQL is unavailable"),
    )

    assert await relay(as_outbox(store), as_transport(RecordingTransport())) == 1


async def test_relay_propagates_cancellation() -> None:
    store = RecordingOutbox(claim_of(pending_row()), fail_finish=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await relay(as_outbox(store), as_transport(RecordingTransport()))
