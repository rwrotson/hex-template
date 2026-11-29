from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app.bootstrap import http
from app.bootstrap.http import create_app
from app.config import Settings


def test_failed_startup_still_shuts_down_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = MagicMock()
    monkeypatch.setattr(http, "configure_tracing", lambda *_args: provider)
    monkeypatch.setattr(FastAPIInstrumentor, "instrument_app", MagicMock())
    monkeypatch.setattr(
        http, "make_container", MagicMock(side_effect=RuntimeError("wiring failed"))
    )
    application = create_app(Settings(environment="test"))

    with pytest.raises(RuntimeError, match="wiring failed"), TestClient(application):
        pass

    provider.shutdown.assert_called_once_with()


def test_tracing_instruments_the_application(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = MagicMock()
    instrument = MagicMock()
    monkeypatch.setattr(http, "configure_tracing", lambda *_args: provider)
    monkeypatch.setattr(FastAPIInstrumentor, "instrument_app", instrument)

    application = create_app(Settings(environment="test", otlp_endpoint="http://collector"))

    instrument.assert_called_once_with(
        application,
        tracer_provider=provider,
        excluded_urls=http.UNTRACED_URLS,
    )


def test_each_lifespan_gets_a_fresh_container(local_settings: Settings) -> None:
    application = create_app(local_settings)
    payload = {"id": "00000000-0000-0000-0000-000000000001", "title": "Todo"}

    with TestClient(application, base_url="http://localhost") as client:
        assert client.post("/api/v1/todos", json=payload).status_code == 201
    with TestClient(application, base_url="http://localhost") as client:
        assert client.post("/api/v1/todos", json=payload).status_code == 201
