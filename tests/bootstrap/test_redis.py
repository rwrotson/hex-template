from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.adapters.inbound.http.health import ReadinessProbe
from app.adapters.outbound.memory.cache import NullCache
from app.adapters.outbound.redis.cache import JsonCache
from app.application.todos.ports import TodoCache
from app.application.todos.use_cases import GetTodo
from app.bootstrap.http import create_app
from app.bootstrap.ioc import make_container
from app.bootstrap.redis import redis_settings
from app.config import AuthSettings, PostgresSettings, RedisSettings, Settings
from app.domain.todos.model import Todo
from tests.adapters.outbound.redis.fakes import FakeRedis
from tests.bootstrap.fakes import with_redis
from tests.bootstrap.test_postgres import FakeEngine, with_engine

REDIS_DSN = "redis://127.0.0.1:1/0"


def configured(*, postgres: bool = False, disabled: bool = False) -> Settings:
    return Settings(
        environment="test",
        readiness_cache_ttl=0,
        auth=AuthSettings(disabled=disabled),
        redis=RedisSettings(dsn=SecretStr(REDIS_DSN), cache_ttl=30),
        postgres=(
            PostgresSettings(dsn=SecretStr("postgresql+psycopg://app:secret@127.0.0.1:1/app"))
            if postgres
            else None
        ),
    )


async def test_redis_replaces_the_null_cache() -> None:
    plain = make_container(Settings(environment="test"))
    container = make_container(configured(), with_redis(FakeRedis()))

    assert isinstance(await plain.get(TodoCache), NullCache)
    assert isinstance(await container.get(TodoCache), JsonCache)
    await plain.close()
    await container.close()


async def test_cached_todo_is_served_from_redis() -> None:
    fake = FakeRedis()
    container = make_container(configured(), with_redis(fake))
    todo = Todo.create(uuid4(), "Cached", None, datetime.now(UTC))
    await (await container.get(TodoCache)).put(todo)

    async with container() as request:
        found = await (await request.get(GetTodo))(todo.id)

    assert found == todo
    await container.close()


async def test_readiness_pings_redis() -> None:
    fake = FakeRedis()
    container = make_container(configured(), with_redis(fake))
    probe = await container.get(ReadinessProbe)

    assert await probe.status() == {"redis": "ok"}

    fake.down = True
    assert await probe.status() == {"redis": "unavailable"}
    await container.close()


async def test_readiness_combines_every_component() -> None:
    fake = FakeRedis()
    container = make_container(
        configured(postgres=True), with_engine(FakeEngine()), with_redis(fake)
    )
    probe = await container.get(ReadinessProbe)

    assert await probe.status() == {"postgres": "ok", "redis": "ok"}

    fake.down = True
    assert await probe.status() == {"postgres": "ok", "redis": "unavailable"}
    await container.close()


def test_unreachable_redis_affects_ready_only() -> None:
    settings = configured(disabled=True)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        live = client.get("/live")
        ready = client.get("/ready")

    assert live.status_code == 200
    assert ready.status_code == 503
    assert ready.json()["dependencies"] == {"redis": "unavailable"}


def test_provider_requires_the_redis_section() -> None:
    with pytest.raises(RuntimeError, match="APP_REDIS__DSN"):
        redis_settings(Settings(environment="test"))
