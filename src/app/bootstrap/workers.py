import argparse
import asyncio
import signal
from collections.abc import Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, final
from uuid import UUID

import structlog
from dishka import AsyncContainer, Provider
from prometheus_client import start_http_server

from app.adapters.inbound.events.consumer import EventConsumer, EventHandler, Retry, wait
from app.adapters.inbound.events.todos import HISTORY_CONSUMER, history_handler
from app.adapters.messaging.transport import Transport
from app.adapters.outbound.sql.outbox import BATCH_SIZE, Outbox, SQLQuarantine, relay
from app.application.errors import DependencyUnavailableError
from app.bootstrap.events import EventsProvider, events_settings
from app.bootstrap.ioc import make_container
from app.bootstrap.readiness import DependencyCheck, Readiness
from app.config import Settings, load_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_tracing

METRICS_PORT: Final[int] = 9100
POLL_SECONDS: Final[float] = 1.0
READINESS_SECONDS: Final[float] = 3.0
START_RETRY_SECONDS: Final[float] = 2.0
SIGNALS: Final[tuple[signal.Signals, ...]] = (signal.SIGTERM, signal.SIGINT)
RELAY: Final[str] = "relay"
RETRY_EVENT: Final[str] = "retry-event"
RELAY_NEEDS: Final[frozenset[str]] = frozenset({"postgres", "events"})

# The container healthcheck tests this file; /tmp is a tmpfs in Compose.
READY_FILE: Final[Path] = Path("/tmp/app-worker-ready")  # noqa: S108

log = structlog.get_logger()


@final
@dataclass(frozen=True, slots=True)
class Consumer:
    """An event consumer: its name (the group suffix), handler and the checks it needs."""

    name: str
    handler: Callable[[AsyncContainer], EventHandler]
    needs: frozenset[str] = frozenset({"postgres", "events"})


# Worker role -> event consumer; add one entry per consumer.
CONSUMERS: Final[Mapping[str, Consumer]] = MappingProxyType(
    {"history": Consumer(HISTORY_CONSUMER, history_handler, frozenset({*RELAY_NEEDS, "mongodb"}))},
)


@final
@dataclass(frozen=True, slots=True)
class Command:
    """A parsed worker command line."""

    role: str
    event_id: UUID | None = None
    metrics_port: int = METRICS_PORT


def parse_args(argv: Sequence[str] | None = None) -> Command:
    """Parse `relay`, a consumer name, or `retry-event UUID`."""
    parser = argparse.ArgumentParser(
        prog="python -m app.bootstrap.workers",
        description="Run the outbox relay or an event consumer, or retry a failed outbox event.",
    )
    parser.add_argument("role", choices=[RELAY, RETRY_EVENT, *CONSUMERS])
    parser.add_argument("event_id", type=UUID, nargs="?", help="outbox event ID for retry-event")
    parser.add_argument(
        "--metrics-port",
        type=int,
        default=METRICS_PORT,
        help=f"Prometheus port (default {METRICS_PORT}); set it to run several workers on one host",
    )
    args = parser.parse_args(argv)
    if (args.role == RETRY_EVENT) != (args.event_id is not None):
        parser.error("an event UUID is required by retry-event and accepted by no other role")
    return Command(args.role, args.event_id, args.metrics_port)


def install_stop(stop: asyncio.Event) -> Callable[[], None]:
    """Set `stop` on SIGTERM or SIGINT; return a function that removes the handlers."""
    loop = asyncio.get_running_loop()
    for signum in SIGNALS:
        loop.add_signal_handler(signum, stop.set)

    def remove() -> None:
        for signum in SIGNALS:
            loop.remove_signal_handler(signum)

    return remove


def mark(ready_file: Path, *, ready: bool) -> None:
    """Create or remove the readiness file (on a tmpfs, so this does not block)."""
    if ready:
        ready_file.touch()
    else:
        ready_file.unlink(missing_ok=True)


async def readiness_loop(
    stop: asyncio.Event,
    readiness: Readiness,
    ready_file: Path,
    interval: float,
) -> None:
    """Keep `ready_file` present while every needed dependency answers; remove it on exit."""
    try:
        while not stop.is_set():
            status = await readiness.status()
            ready = all(value == "ok" for value in status.values())
            mark(ready_file, ready=ready)
            if not ready:
                log.warning("worker_not_ready", dependencies=status)
            await wait(stop, interval)
    finally:
        mark(ready_file, ready=False)


async def start(transport: Transport, stop: asyncio.Event) -> bool:
    """Start the transport, retrying while the broker is down; `False` if stopped first."""
    while not stop.is_set():
        try:
            await transport.start()
        except Exception as error:  # noqa: BLE001 - any start failure is retried
            log.warning("transport_start_failed", error=type(error).__name__)
        else:
            return True
        await wait(stop, START_RETRY_SECONDS)
    return False


async def relay_loop(outbox: Outbox, transport: Transport, stop: asyncio.Event) -> None:
    """Publish outbox batches until stopped; a full batch is followed by the next at once."""
    if not await start(transport, stop):
        return
    while not stop.is_set():
        try:
            claimed = await relay(outbox, transport)
        except DependencyUnavailableError as error:
            log.warning("outbox_unavailable", error=str(error))
            claimed = 0
        if claimed < BATCH_SIZE:
            await wait(stop, POLL_SECONDS)


async def worker_readiness(
    container: AsyncContainer,
    settings: Settings,
    role: str,
    needs: frozenset[str],
) -> Readiness:
    """Select the checks a role needs; a missing check means its component is not configured."""
    checks = await container.get(list[DependencyCheck])
    missing = needs - {check.name for check in checks}
    if missing:
        raise SystemExit(f"The {role} worker needs {', '.join(sorted(missing))}; configure it")
    return Readiness(
        [check for check in checks if check.name in needs],
        timeout=settings.readiness_timeout,
        cache_ttl=0,
    )


async def serve(
    settings: Settings,
    role: str,
    stop: asyncio.Event,
    *extra: Provider,
    ready_file: Path = READY_FILE,
    interval: float = READINESS_SECONDS,
) -> None:
    """Run the relay or a consumer with a readiness file until `stop` is set."""
    events = events_settings(settings)
    container = make_container(settings, EventsProvider(), *extra)
    async with AsyncExitStack() as stack:
        stack.push_async_callback(container.close)
        consumer = CONSUMERS.get(role)
        readiness = await worker_readiness(
            container,
            settings,
            role,
            RELAY_NEEDS if consumer is None else consumer.needs,
        )
        stack.callback(readiness.close)
        transport = await container.get(Transport)
        # Stop consuming before the container closes the clients that handlers use.
        stack.push_async_callback(transport.stop)

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(readiness_loop(stop, readiness, ready_file, interval))
            if consumer is None:
                await relay_loop(await container.get(Outbox), transport, stop)
            else:
                handler = EventConsumer(
                    consumer.name,
                    consumer.handler(container),
                    await container.get(SQLQuarantine),
                    stop,
                    Retry(events.delivery_attempts),
                )
                transport.subscribe(f"{events.consumer_group_prefix}.{consumer.name}", handler)
                await start(transport, stop)


async def run(settings: Settings, role: str) -> None:
    """Serve a role until SIGTERM or SIGINT."""
    stop = asyncio.Event()
    remove = install_stop(stop)
    try:
        await serve(settings, role, stop)
    finally:
        remove()


async def retry_event(settings: Settings, event_id: UUID, *extra: Provider) -> bool:
    """Make a failed outbox event pending again; `False` when no failed event has that ID."""
    container = make_container(settings, EventsProvider(), *extra)
    try:
        return await (await container.get(Outbox)).retry(event_id)
    finally:
        await container.close()


def main(argv: Sequence[str] | None = None) -> None:
    """Run a worker command with logging, tracing and, for long-running roles, metrics."""
    command = parse_args(argv)
    settings = load_settings()
    if settings.events is None:
        raise SystemExit("Event workers require APP_EVENTS__* and APP_POSTGRES__DSN")
    configure_logging(settings.log_level, settings.resolved_log_format)
    tracer_provider = configure_tracing(settings.otlp_endpoint, f"{settings.name} {command.role}")
    try:
        if command.event_id is not None:
            if not asyncio.run(retry_event(settings, command.event_id)):
                raise SystemExit(f"No failed outbox event {command.event_id}")
            log.info("outbox_event_retried", event_id=str(command.event_id))
            return
        server, _ = start_http_server(command.metrics_port)
        try:
            asyncio.run(run(settings, command.role))
        finally:
            server.shutdown()
            server.server_close()
    finally:
        if tracer_provider is not None:
            tracer_provider.shutdown()


if __name__ == "__main__":
    main()
