import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.bootstrap.http import create_app
from app.config import AuthSettings, Settings


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="collect tests/integration")


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    if collection_path.name == "integration" and collection_path.parent.name == "tests":
        return not config.getoption("--live")
    return None


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the developer's APP_* variables and .env file out of every test."""
    for name in list(os.environ):
        if name.startswith("APP_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    """Undo the global logging setup that every application lifespan performs."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    config = structlog.get_config()

    yield

    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers = handlers
    root.setLevel(level)  # Unlike assigning .level, this clears cached isEnabledFor results.
    structlog.configure(**config)


@pytest.fixture
def settings() -> Settings:
    """Provide settings for an isolated test application."""
    return Settings(environment="test", readiness_cache_ttl=0)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    """Create an application from the test settings."""
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Run an application lifespan for HTTP tests."""
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


@pytest.fixture
def local_settings() -> Settings:
    """Provide test settings with authentication disabled."""
    return Settings(environment="test", readiness_cache_ttl=0, auth=AuthSettings(disabled=True))


@pytest.fixture
def local_client(local_settings: Settings) -> Iterator[TestClient]:
    """Run an application whose requests act as the local principal."""
    with TestClient(create_app(local_settings), base_url="http://localhost") as test_client:
        yield test_client
