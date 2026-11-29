from datetime import datetime
from types import TracebackType
from typing import Self, override
from uuid import UUID

from opentelemetry import propagate
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.outbound.sql.outbox import OutboxRow
from app.application.ports import JsonValue, UnitOfWork
from app.core.metrics import observe_database_operation


class SQLUnitOfWork(UnitOfWork):
    """One database transaction; events are staged as outbox rows when `stage_events` is set."""

    def __init__(self, session: AsyncSession, *, stage_events: bool) -> None:
        self.session = session
        self._stage_events = stage_events

    @override
    async def __aenter__(self) -> Self:
        """Begin the transaction."""
        await self.session.begin()
        return self

    @override
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Roll back unless the changes were committed."""
        if self.session.in_transaction():
            await self.session.rollback()

    @override
    async def commit(self) -> None:
        """Commit staged rows and events together."""
        async with observe_database_operation("postgres", "commit"):
            await self.session.commit()

    def stage(
        self,
        event_id: UUID,
        key: str,
        payload: dict[str, JsonValue],
        occurred_at: datetime,
    ) -> None:
        """Add an outbox row with the current trace context; a no-op without an events component."""
        if not self._stage_events:
            return
        trace_context: dict[str, str] = {}
        propagate.inject(trace_context)
        self.session.add(
            OutboxRow(
                id=event_id,
                key=key,
                payload=payload,
                state="pending",
                attempts=0,
                created_at=occurred_at,
                trace_context=trace_context,
                available_at=occurred_at,
            ),
        )
