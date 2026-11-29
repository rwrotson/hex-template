from typing import cast
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr
from taskiq import InMemoryBroker

from app.bootstrap import jobs as worker
from app.bootstrap import taskiq as bootstrap_taskiq
from app.config import JobsSettings, RedisSettings, Settings


@pytest.fixture(autouse=True)
def memory_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bootstrap_taskiq, "make_broker", lambda jobs, redis: InMemoryBroker())
    monkeypatch.setattr(worker, "_runtime", None)


def configured(**overrides: object) -> Settings:
    return Settings(
        environment="test",
        redis=RedisSettings(dsn=SecretStr("redis://127.0.0.1:1/0")),
        jobs=JobsSettings(),
        **overrides,  # type: ignore[arg-type]
    )


async def test_worker_lifecycle_owns_container_metrics_and_telemetry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = MagicMock()
    start = MagicMock(return_value=(server, None))
    monkeypatch.setattr(worker, "start_http_server", start)
    runtime = worker.make_worker_runtime(configured())
    broker = cast("InMemoryBroker", runtime.broker)
    broker.is_worker_process = True

    await broker.startup()
    container = broker.state.container
    await broker.shutdown()

    start.assert_called_once_with(worker.METRICS_PORT)
    server.shutdown.assert_called_once_with()
    server.server_close.assert_called_once_with()
    assert container is not None


async def test_worker_shutdown_stops_the_tracer_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = MagicMock()
    monkeypatch.setattr(worker, "start_http_server", MagicMock(return_value=(MagicMock(), None)))
    monkeypatch.setattr(worker, "configure_tracing", MagicMock(return_value=provider))
    broker = cast("InMemoryBroker", worker.make_worker_runtime(configured()).broker)
    broker.is_worker_process = True

    await broker.startup()
    await broker.shutdown()

    provider.shutdown.assert_called_once_with()


def test_broker_is_created_lazily_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_REDIS__DSN", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("APP_JOBS__TRANSPORT", "redis")

    first = worker.get_broker()

    assert first is worker.get_broker()
    assert worker.__getattr__("broker") is first


def test_broker_requires_configured_jobs() -> None:
    with pytest.raises(RuntimeError, match="APP_JOBS"):
        worker.get_broker()


def test_unknown_module_attributes_are_missing() -> None:
    with pytest.raises(AttributeError):
        worker.__getattr__("other")
