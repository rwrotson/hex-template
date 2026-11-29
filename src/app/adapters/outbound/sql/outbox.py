import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal, final
from uuid import UUID, uuid4

import structlog
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind
from sqlalchemy import DateTime, String, Text, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.adapters.messaging.transport import Transport
from app.adapters.outbound.sql.base import Base
from app.application.errors import DependencyUnavailableError
from app.application.ports import JsonValue
from app.core.metrics import (
    OUTBOX_FAILED,
    OUTBOX_OLDEST_AGE,
    OUTBOX_PENDING,
    OUTBOX_PUBLICATIONS,
    observe_database_operation,
)

BACKEND: Final[str] = "postgres"
BATCH_SIZE: Final[int] = 10
LEASE: Final[timedelta] = timedelta(seconds=30)
MAX_BACKOFF_SECONDS: Final[int] = 300
PUBLISH_TIMEOUT: Final[float] = 5.0
REASON_MAX_LENGTH: Final[int] = 2000

type OutboxState = Literal["pending", "delivered", "failed"]

log = structlog.get_logger()
tracer = trace.get_tracer(__name__)


class OutboxRow(Base):
    """An event staged in the transaction that changed its aggregate, awaiting delivery."""

    __tablename__ = "outbox"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(String(12), index=True)
    attempts: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trace_context: Mapped[dict[str, str]] = mapped_column(JSONB)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    last_error: Mapped[str | None] = mapped_column(Text)


class QuarantineRow(Base):
    """A consumed message that could not be processed, kept for inspection and replay."""

    __tablename__ = "event_quarantine"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


@asynccontextmanager
async def database(operation: str) -> AsyncIterator[None]:
    """Observe an operation and report driver failures as an unavailable dependency."""
    try:
        async with observe_database_operation(BACKEND, operation):
            yield
    except (SQLAlchemyError, OSError) as error:
        raise DependencyUnavailableError(
            f"PostgreSQL is unavailable: {type(error).__name__}"
        ) from error


@final
@dataclass(frozen=True, slots=True)
class ClaimedEvent:
    """An outbox event leased to one relay; only the lease holder may finish it."""

    id: UUID
    token: UUID
    attempts: int
    key: str
    payload: dict[str, JsonValue]
    trace_context: dict[str, str]


@final
@dataclass(frozen=True, slots=True)
class OutboxStats:
    """Outbox backlog sampled by the relay."""

    pending: int
    failed: int
    oldest_pending_seconds: float


@final
class Outbox:
    """Leased access to outbox rows; concurrent relays skip each other's rows."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], *, max_attempts: int) -> None:
        self._sessions = sessions
        self._max_attempts = max_attempts

    async def claim(self, limit: int = BATCH_SIZE) -> list[ClaimedEvent]:
        """Lease due pending events whose previous lease is absent or expired."""
        async with database("outbox.claim"), self._sessions.begin() as session:
            now: datetime = (await session.execute(select(func.now()))).scalar_one()
            query = (
                select(OutboxRow)
                .where(
                    OutboxRow.state == "pending",
                    OutboxRow.available_at <= now,
                    or_(OutboxRow.lease_until.is_(None), OutboxRow.lease_until <= now),
                )
                .order_by(OutboxRow.available_at, OutboxRow.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            claims: list[ClaimedEvent] = []
            for row in await session.scalars(query):
                token = uuid4()
                row.lease_until, row.lease_token = now + LEASE, token
                claim = ClaimedEvent(
                    row.id,
                    token,
                    row.attempts,
                    row.key,
                    row.payload,
                    row.trace_context,
                )
                claims.append(claim)
            return claims

    async def finish(self, claim: ClaimedEvent, error: str | None) -> OutboxState:
        """Record a publication; a failure is retried with backoff until attempts run out."""
        attempts = claim.attempts + 1
        state: OutboxState
        if error is None:
            state = "delivered"
        else:
            state = "failed" if attempts >= self._max_attempts else "pending"
        backoff = timedelta(seconds=min(2**attempts, MAX_BACKOFF_SECONDS))
        statement = (
            update(OutboxRow)
            .where(OutboxRow.id == claim.id, OutboxRow.lease_token == claim.token)
            .values(
                state=state,
                attempts=attempts,
                last_error=error,
                available_at=func.now() + backoff,
                lease_until=None,
                lease_token=None,
            )
        )
        async with database("outbox.finish"), self._sessions.begin() as session:
            await session.execute(statement)
        return state

    async def retry(self, event_id: UUID) -> bool:
        """Make a failed event pending again with fresh attempts; `False` if none matched."""
        statement = (
            update(OutboxRow)
            .where(OutboxRow.id == event_id, OutboxRow.state == "failed")
            .values(state="pending", attempts=0, last_error=None, available_at=func.now())
            .returning(OutboxRow.id)
        )
        async with database("outbox.retry"), self._sessions.begin() as session:
            result = await session.execute(statement)
            return result.scalar_one_or_none() is not None

    async def stats(self) -> OutboxStats:
        """Count pending and failed events and measure the age of the oldest pending one."""
        pending = OutboxRow.state == "pending"
        statement = select(
            func.count().filter(pending),
            func.count().filter(OutboxRow.state == "failed"),
            func.extract("epoch", func.now() - func.min(OutboxRow.created_at).filter(pending)),
        ).where(OutboxRow.state.in_(["pending", "failed"]))
        async with database("outbox.stats"), self._sessions() as session:
            result = await session.execute(statement)
            pending_count, failed_count, age = result.one()
        return OutboxStats(pending_count, failed_count, max(0.0, float(age or 0)))


async def deliver(outbox: Outbox, transport: Transport, claim: ClaimedEvent) -> bool:
    """Publish a claimed event in the trace of the request that staged it and record the result."""
    error: str | None = None
    with (
        structlog.contextvars.bound_contextvars(event_id=str(claim.id)),
        tracer.start_as_current_span(
            "outbox.publish",
            context=propagate.extract(claim.trace_context),
            kind=SpanKind.PRODUCER,
        ),
    ):
        headers = {"content-type": "application/json"}
        propagate.inject(headers)
        try:
            async with asyncio.timeout(PUBLISH_TIMEOUT):
                await transport.publish(
                    json.dumps(claim.payload).encode(),
                    key=claim.key,
                    message_id=str(claim.id),
                    headers=headers,
                )
        except Exception as exc:  # noqa: BLE001 - every publish failure is recorded and retried
            error = type(exc).__name__
            log.warning("outbox_publish_failed", attempt=claim.attempts + 1, error=error)
        state = await outbox.finish(claim, error)
    OUTBOX_PUBLICATIONS.labels(status=state).inc()
    if state == "failed":
        log.error("outbox_event_failed", event_id=str(claim.id), attempts=claim.attempts + 1)
    return error is None


async def relay(outbox: Outbox, transport: Transport) -> int:
    """Deliver one batch of due events, sample the outbox gauges and return the batch size."""
    claims = await outbox.claim()
    results = await asyncio.gather(
        *(deliver(outbox, transport, claim) for claim in claims),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, Exception):
            # The lease expires and the event is published again: delivery is at least once.
            log.warning("outbox_completion_failed", error=type(result).__name__)
        elif isinstance(result, BaseException):
            raise result

    stats = await outbox.stats()
    OUTBOX_PENDING.set(stats.pending)
    OUTBOX_FAILED.set(stats.failed)
    OUTBOX_OLDEST_AGE.set(stats.oldest_pending_seconds)
    return len(claims)


@final
class SQLQuarantine:
    """Keeps consumed messages that cannot be applied, once per distinct body."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, raw: bytes, reason: str) -> None:
        """Store the message body and the reason it was rejected."""
        statement = (
            insert(QuarantineRow)
            .values(
                id=hashlib.sha256(raw).hexdigest(),
                payload=raw.decode("utf-8", errors="replace"),
                reason=reason[:REASON_MAX_LENGTH],
                created_at=func.now(),
            )
            .on_conflict_do_nothing(index_elements=[QuarantineRow.id])
        )
        async with database("quarantine.add"), self._sessions.begin() as session:
            await session.execute(statement)
