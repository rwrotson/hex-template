import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.outbound.memory.todos import MemoryTodoUnitOfWork
from app.adapters.outbound.sql.todos import SQLTodoUnitOfWork
from app.application.todos.ports import TodoUnitOfWork
from app.bootstrap.http import create_app
from app.bootstrap.ioc import make_container
from app.bootstrap.postgres import postgres_settings
from app.config import AuthSettings, PostgresSettings, Settings
from tests.bootstrap.fakes import FakeEngine, with_engine

DSN = "postgresql+psycopg://app:secret@127.0.0.1:1/app"


def configured(*, disabled: bool = False) -> Settings:
    """Settings that enable PostgreSQL without a reachable server."""
    return Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(disabled=disabled),
        postgres=PostgresSettings(dsn=SecretStr(DSN), pool_size=2, connect_timeout=1),
    )


async def test_postgres_replaces_the_memory_unit_of_work() -> None:
    container = make_container(configured())

    async with container() as request:
        postgres_uow = await request.get(TodoUnitOfWork)
        session = await request.get(AsyncSession)
    memory = make_container(Settings(environment="test"))
    async with memory() as request:
        memory_uow = await request.get(TodoUnitOfWork)

    assert isinstance(postgres_uow, SQLTodoUnitOfWork)
    assert isinstance(memory_uow, MemoryTodoUnitOfWork)
    assert postgres_uow.session is session
    await container.close()
    await memory.close()


async def test_readiness_probes_the_migrated_schema() -> None:
    engine = FakeEngine()
    container = make_container(configured(), with_engine(engine))

    status = await (await container.get(ReadinessProbe)).status()

    assert status == {"postgres": "ok"}
    assert engine.statements == ["SELECT 1 FROM alembic_version"]
    await container.close()


async def test_unmigrated_database_reads_as_not_ready() -> None:
    container = make_container(configured(), with_engine(FakeEngine(OSError("no table"))))

    assert await (await container.get(ReadinessProbe)).status() == {"postgres": "unavailable"}
    await container.close()


def test_unreachable_database_affects_ready_only() -> None:
    with TestClient(create_app(configured()), base_url="http://localhost") as client:
        live = client.get("/live")
        ready = client.get("/ready")

    assert live.status_code == 200
    assert ready.status_code == 503
    assert ready.json()["dependencies"] == {"postgres": "unavailable"}


def test_provider_requires_the_postgres_section() -> None:
    with pytest.raises(RuntimeError, match="APP_POSTGRES__DSN"):
        postgres_settings(Settings(environment="test"))
