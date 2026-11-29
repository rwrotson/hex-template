import asyncio
import contextvars
import io
import json
import logging

import pytest
import structlog
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import REGISTRY

from app.core.logging import configure_logging
from app.core.metrics import observe_database_operation
from app.core.telemetry import configure_tracing


def test_json_logs_include_trace_context(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", "json")
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("work") as span:
        structlog.get_logger("test").info("inside_span", answer=42)
    structlog.get_logger("test").info("outside_span")

    inside, outside = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert inside["event"] == "inside_span"
    assert inside["answer"] == 42
    assert inside["level"] == "info"
    assert inside["trace_id"] == format(span.get_span_context().trace_id, "032x")
    assert "trace_id" not in outside


def test_logs_go_to_the_given_stream(capsys: pytest.CaptureFixture[str]) -> None:
    stream = io.StringIO()
    configure_logging("INFO", "json", stream)

    structlog.get_logger("test").info("to_stream")

    assert json.loads(stream.getvalue())["event"] == "to_stream"
    assert capsys.readouterr().out == ""


def test_uvicorn_access_log_is_silenced() -> None:
    configure_logging("INFO", "json")

    assert not logging.getLogger("uvicorn.access").hasHandlers()
    assert logging.getLogger("uvicorn.error").hasHandlers()


def test_http_client_request_logs_are_quiet() -> None:
    configure_logging("INFO", "json")

    assert not logging.getLogger("httpx2").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx2").isEnabledFor(logging.WARNING)


def test_console_logs_are_human_readable(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG", "console")
    logging.getLogger("stdlib").debug("from stdlib")

    output = capsys.readouterr().out
    assert "from stdlib" in output
    assert not output.lstrip().startswith("{")


def test_tracing_is_enabled_only_with_an_endpoint() -> None:
    assert configure_tracing(None, "test") is None

    provider = configure_tracing("http://127.0.0.1:4318/v1/traces", "test")

    assert isinstance(provider, TracerProvider)
    assert provider.resource.attributes["service.name"] == "test"
    provider.shutdown()


async def test_fresh_context_task_does_not_inherit_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", "json")
    log = structlog.get_logger("test")

    async def work(event: str) -> None:
        log.info(event)

    structlog.contextvars.bind_contextvars(request_id="req-1")
    try:
        await asyncio.create_task(work("inherited"))
        await asyncio.create_task(work("isolated"), context=contextvars.Context())
    finally:
        structlog.contextvars.clear_contextvars()

    inherited, isolated = (json.loads(line) for line in capsys.readouterr().out.splitlines())
    assert inherited["request_id"] == "req-1"
    assert "request_id" not in isolated


async def test_database_operations_are_counted_by_result() -> None:
    labels = {"backend": "test", "operation": "observe"}

    def count(result: str) -> float:
        value = REGISTRY.get_sample_value(
            "app_database_operations_total", {**labels, "result": result}
        )
        return value or 0.0

    before_ok, before_error = count("ok"), count("error")
    async with observe_database_operation("test", "observe"):
        pass
    with pytest.raises(RuntimeError):
        async with observe_database_operation("test", "observe"):
            raise RuntimeError("failed")

    assert (count("ok"), count("error")) == (before_ok + 1, before_error + 1)
