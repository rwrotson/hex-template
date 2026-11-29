import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final, Literal, Protocol, final

import structlog
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind
from pydantic import ValidationError

from app.adapters.messaging.transport import Delivery
from app.application.errors import ConflictError, DependencyUnavailableError
from app.core.metrics import EVENTS_CONSUMED

QUARANTINE_RETRY_SECONDS: Final[float] = 2.0

type EventHandler = Callable[[bytes], Awaitable[None]]
type Outcome = Literal["processed", "quarantined", "released"]

log = structlog.get_logger()
tracer = trace.get_tracer(__name__)


class Quarantine(Protocol):
    """Storage for consumed messages that cannot be applied."""

    async def add(self, raw: bytes, reason: str) -> None:
        """Keep a message body with the reason; raise `DependencyUnavailableError` on outage."""
        ...


async def wait(stop: asyncio.Event, delay: float) -> bool:
    """Sleep up to `delay` seconds, waking early on `stop`; return whether it is set."""
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(delay):
            await stop.wait()
    return stop.is_set()


def describe(error: Exception) -> str:
    """Name an error for the quarantine reason."""
    return f"{type(error).__name__}: {error}"


@final
@dataclass(frozen=True, slots=True)
class Retry:
    """Handler attempts while a dependency is unavailable, with exponential backoff."""

    attempts: int
    backoff: float = 1.0

    def delay(self, attempt: int) -> float:
        """Seconds to wait after a failed attempt (counted from 1)."""
        return self.backoff * 2.0 ** (attempt - 1)


@final
class EventConsumer:
    """Apply deliveries at least once: ack after success, quarantine poison, release on stop."""

    def __init__(
        self,
        name: str,
        handler: EventHandler,
        quarantine: Quarantine,
        stop: asyncio.Event,
        retry: Retry,
    ) -> None:
        self.name = name
        self._handler = handler
        self._quarantine = quarantine
        self._stop = stop
        self._retry = retry

    async def __call__(self, delivery: Delivery) -> None:
        """Process one delivery in the trace of the request that produced it."""
        with tracer.start_as_current_span(
            self.name,
            context=propagate.extract(dict(delivery.headers)),
            kind=SpanKind.CONSUMER,
        ):
            outcome = await self._process(delivery)
        EVENTS_CONSUMED.labels(consumer=self.name, status=outcome).inc()

    async def _process(self, delivery: Delivery) -> Outcome:
        try:
            handled = await self._handle(delivery.body)
        except (ValidationError, ConflictError, DependencyUnavailableError) as error:
            log.warning("event_rejected", consumer=self.name, error=type(error).__name__)
            reason = describe(error)
        except Exception as error:
            # An unexpected error is not retried in place: quarantine keeps the message for replay.
            log.exception("event_handler_failed", consumer=self.name)
            reason = describe(error)
        else:
            if not handled:
                await delivery.release()
                return "released"
            await delivery.ack()
            return "processed"

        if not await self._keep(delivery.body, reason):
            await delivery.release()
            return "released"
        await delivery.ack()
        return "quarantined"

    async def _handle(self, body: bytes) -> bool:
        """Run the handler, retrying while a dependency is unavailable; `False` if stopped first."""
        attempt = 1
        while not self._stop.is_set():
            try:
                await self._handler(body)
            except DependencyUnavailableError:
                if attempt >= self._retry.attempts:
                    raise
                log.warning("event_dependency_unavailable", consumer=self.name, attempt=attempt)
            else:
                return True
            if await wait(self._stop, self._retry.delay(attempt)):
                break
            attempt += 1
        return False

    async def _keep(self, body: bytes, reason: str) -> bool:
        """Quarantine the message until it is stored; `False` if stopped first."""
        while not self._stop.is_set():
            try:
                await self._quarantine.add(body, reason)
            except DependencyUnavailableError:
                log.warning("event_quarantine_unavailable", consumer=self.name)
            else:
                return True
            await wait(self._stop, QUARANTINE_RETRY_SECONDS)
        return False
