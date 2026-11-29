import asyncio
from collections.abc import Awaitable, Callable
from typing import Final, final
from uuid import UUID

import structlog
from opentelemetry import propagate, trace
from taskiq import AsyncBroker

from app.adapters.outbound.redis.jobs import Submit
from app.config import JobsSettings, RedisSettings
from app.core.metrics import JOBS

# Executes one job in the worker and returns whether it stored a result.
type Run = Callable[[UUID, str], Awaitable[bool]]

IDLE_TIMEOUT_MS: Final[int] = 65_000
CONSUMER_START: Final[str] = "0"


def make_broker(jobs: JobsSettings, redis: RedisSettings) -> AsyncBroker:
    """Create the broker of the configured transport; the drivers are imported on demand."""
    if jobs.transport == "rabbitmq":
        if jobs.rabbitmq_url is None:
            raise RuntimeError("APP_JOBS__RABBITMQ_URL is required for the rabbitmq transport")

        from taskiq_aio_pika import AioPikaBroker, Queue  # noqa: PLC0415 - optional extra

        return AioPikaBroker(
            jobs.rabbitmq_url.get_secret_value(),
            task_queues=[Queue(name=jobs.queue_name)],
        )

    from taskiq_redis import RedisStreamBroker  # noqa: PLC0415 - optional extra

    return RedisStreamBroker(
        redis.dsn.get_secret_value(),
        queue_name=jobs.queue_name,
        consumer_id=CONSUMER_START,
        idle_timeout=IDLE_TIMEOUT_MS,
        max_connection_pool_size=redis.max_connections,
        socket_timeout=redis.socket_timeout,
        socket_connect_timeout=redis.socket_connect_timeout,
    )


@final
class TaskiqSubmitter:
    """Registers job kinds on a broker and submits them, carrying the trace context."""

    def __init__(self, broker: AsyncBroker) -> None:
        self.broker = broker
        self._lock = asyncio.Lock()
        self._connected = False

    async def connect(self) -> None:
        """Start the broker on first use; also serves as the submitting side's readiness check."""
        async with self._lock:
            if not self._connected:
                await self.broker.startup()
                self._connected = True

    async def close(self) -> None:
        """Shut the broker down if the submitting side connected it."""
        async with self._lock:
            if self._connected:
                self._connected = False
                await self.broker.shutdown()

    def register(self, name: str, run: Run) -> Submit:
        """Register a job kind; return the function that enqueues one job of it."""

        @self.broker.task(task_name=name)
        async def execute(job_id: str, owner: str, trace_headers: dict[str, str]) -> None:
            with (
                structlog.contextvars.bound_contextvars(job_id=job_id, job=name),
                trace.get_tracer(__name__).start_as_current_span(
                    name,
                    context=propagate.extract(trace_headers),
                ),
            ):
                succeeded = await run(UUID(job_id), owner)
                JOBS.labels(job=name, status="succeeded" if succeeded else "unsuccessful").inc()

        async def submit(job_id: UUID, owner: str) -> None:
            await self.connect()
            headers: dict[str, str] = {}
            propagate.inject(headers)
            await execute.kicker().with_task_id(str(job_id)).kiq(str(job_id), owner, headers)

        return submit
