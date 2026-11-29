from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

import pytest
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.outbound.sql.outbox import OutboxRow
from app.adapters.outbound.sql.unit_of_work import SQLUnitOfWork
from tests.adapters.outbound.sql.fakes import FakeSession

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def unit_of_work(session: FakeSession, *, stage_events: bool = True) -> SQLUnitOfWork:
    """Build a unit of work over a recording session."""
    return SQLUnitOfWork(cast("AsyncSession", session), stage_events=stage_events)


async def test_commit_ends_the_transaction_without_a_rollback() -> None:
    session = FakeSession()

    async with unit_of_work(session) as uow:
        await uow.commit()

    assert session.calls == ["begin", "commit"]


async def test_leaving_without_commit_rolls_back() -> None:
    session = FakeSession()

    async with unit_of_work(session):
        pass

    assert session.calls == ["begin", "rollback"]


async def test_failure_rolls_back_and_propagates() -> None:
    session = FakeSession()

    async def fail() -> None:
        async with unit_of_work(session):
            raise RuntimeError("use case failed")

    with pytest.raises(RuntimeError, match="use case failed"):
        await fail()

    assert session.calls == ["begin", "rollback"]


def test_stage_adds_an_outbox_row_with_the_trace_context() -> None:
    session = FakeSession()
    event_id = uuid4()
    context = SpanContext(1, 2, is_remote=False, trace_flags=TraceFlags(TraceFlags.SAMPLED))

    with trace.use_span(NonRecordingSpan(context)):
        unit_of_work(session).stage(event_id, "key", {"type": "x"}, NOW)

    (row,) = session.added
    assert isinstance(row, OutboxRow)
    assert (row.id, row.key, row.payload, row.state, row.attempts) == (
        event_id,
        "key",
        {"type": "x"},
        "pending",
        0,
    )
    assert row.created_at == row.available_at == NOW
    assert row.trace_context["traceparent"].startswith("00-00000000000000000000000000000001-")


def test_stage_is_a_no_op_without_an_events_component() -> None:
    session = FakeSession()

    unit_of_work(session, stage_events=False).stage(uuid4(), "key", {}, NOW)

    assert session.added == []
