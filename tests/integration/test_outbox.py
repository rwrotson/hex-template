import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.outbound.sql.outbox import Outbox, OutboxRow, SQLQuarantine
from app.adapters.outbound.sql.todos import SQLTodoUnitOfWork
from app.domain.todos.model import Todo, TodoEvent

pytestmark = pytest.mark.enable_socket


@pytest.fixture
async def sessions(postgres_dsn: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(postgres_dsn)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE todos, outbox, event_quarantine"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def stage(sessions: async_sessionmaker[AsyncSession], count: int) -> list[TodoEvent]:
    events = []
    async with sessions() as session, SQLTodoUnitOfWork(session, stage_events=True) as uow:
        for _ in range(count):
            todo = Todo.create(uuid4(), "Outbox", None, datetime.now(UTC))
            await uow.todos.insert(todo)
            event = TodoEvent.of(todo, "todo.created")
            await uow.add_event(event)
            events.append(event)
        await uow.commit()
    return events


async def state_of(sessions: async_sessionmaker[AsyncSession], event: TodoEvent) -> OutboxRow:
    async with sessions() as session:
        row = await session.get(OutboxRow, event.event_id)
    assert row is not None
    return row


async def test_concurrent_claims_lease_disjoint_events(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await stage(sessions, 15)
    outbox = Outbox(sessions, max_attempts=3)

    first, second = await asyncio.gather(outbox.claim(), outbox.claim())

    assert len(first) + len(second) == 15
    assert not {claim.id for claim in first} & {claim.id for claim in second}
    assert await outbox.claim() == []


async def test_finish_retries_with_backoff_then_fails_and_retry_resets(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    (event,) = await stage(sessions, 1)
    outbox = Outbox(sessions, max_attempts=2)

    (claim,) = await outbox.claim()
    assert await outbox.finish(claim, "ConnectionError") == "pending"
    assert await outbox.claim() == []
    async with sessions.begin() as session:
        await session.execute(update(OutboxRow).values(available_at=datetime.now(UTC)))
    (claim,) = await outbox.claim()
    assert await outbox.finish(claim, "ConnectionError") == "failed"
    stats = await outbox.stats()
    assert (stats.pending, stats.failed) == (0, 1)

    assert await outbox.retry(event.event_id) is True
    assert await outbox.retry(event.event_id) is False
    (claim,) = await outbox.claim()
    assert claim.attempts == 0
    assert await outbox.finish(claim, None) == "delivered"
    row = await state_of(sessions, event)
    assert (row.state, row.attempts, row.lease_token) == ("delivered", 1, None)


async def test_a_stale_lease_cannot_finish_a_reclaimed_event(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    (event,) = await stage(sessions, 1)
    outbox = Outbox(sessions, max_attempts=3)
    (stale,) = await outbox.claim()
    async with sessions.begin() as session:
        await session.execute(update(OutboxRow).values(lease_until=datetime.now(UTC)))

    (current,) = await outbox.claim()
    await outbox.finish(stale, None)

    row = await state_of(sessions, event)
    assert (row.state, row.lease_token) == ("pending", current.token)
    stats = await outbox.stats()
    assert stats.pending == 1
    assert stats.oldest_pending_seconds >= 0


async def test_quarantine_keeps_one_row_per_body(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    quarantine = SQLQuarantine(sessions)

    await quarantine.add(b"not json", "ValidationError: invalid")
    await quarantine.add(b"not json", "ValidationError: again")

    async with sessions() as session:
        rows = (await session.execute(text("SELECT payload, reason FROM event_quarantine"))).all()
    assert [tuple(row) for row in rows] == [("not json", "ValidationError: invalid")]
