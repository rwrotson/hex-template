from typing import Final

from prometheus_client import start_http_server
from taskiq import AsyncBroker, TaskiqEvents, TaskiqState

from app.bootstrap.ioc import make_container
from app.bootstrap.taskiq import JobsRuntime
from app.config import Settings, load_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_tracing

METRICS_PORT: Final[int] = 9100

_runtime: JobsRuntime | None = None


def make_worker_runtime(settings: Settings) -> JobsRuntime:
    """Build the jobs runtime whose worker owns a container, telemetry and a metrics server."""
    runtime = JobsRuntime(settings)

    async def startup(state: TaskiqState) -> None:
        configure_logging(settings.log_level, settings.resolved_log_format)
        state.tracer_provider = configure_tracing(settings.otlp_endpoint, f"{settings.name} jobs")
        state.metrics_server, _ = start_http_server(METRICS_PORT)
        state.container = make_container(settings)

    async def shutdown(state: TaskiqState) -> None:
        try:
            await state.container.close()
        finally:
            state.metrics_server.shutdown()
            state.metrics_server.server_close()
            if state.tracer_provider is not None:
                state.tracer_provider.shutdown()

    runtime.broker.on_event(TaskiqEvents.WORKER_STARTUP)(startup)
    runtime.broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)(shutdown)
    return runtime


def get_broker() -> AsyncBroker:
    """Return the worker broker, creating it from the environment on first use."""
    global _runtime  # noqa: PLW0603 - the worker CLI imports one broker per process
    if _runtime is None:
        _runtime = make_worker_runtime(load_settings())
    return _runtime.broker


def __getattr__(name: str) -> AsyncBroker:
    """Serve `broker` lazily so importing this module needs no configured jobs."""
    if name == "broker":
        return get_broker()
    raise AttributeError(name)
