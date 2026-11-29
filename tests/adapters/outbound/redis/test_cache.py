from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from redis.asyncio import Redis

from app.adapters.outbound.redis.cache import JsonCache
from app.domain.todos.model import Todo
from tests.adapters.outbound.redis.fakes import FakeRedis


def make_cache(fake: FakeRedis) -> JsonCache[object, Todo]:
    return JsonCache(cast("Redis", fake), "test", Todo, key_of=lambda todo: todo.id, ttl=30)


def make_todo() -> Todo:
    return Todo.create(uuid4(), "Todo", "details", datetime.now(UTC))


async def test_value_round_trips_with_a_ttl() -> None:
    fake = FakeRedis()
    cache = make_cache(fake)
    todo = make_todo()

    await cache.put(todo)

    assert await cache.get(todo.id) == todo
    assert fake.expiry == {cache.key(todo.id): 30}


async def test_invalidate_removes_the_value() -> None:
    cache = make_cache(FakeRedis())
    todo = make_todo()
    await cache.put(todo)

    await cache.invalidate(todo.id)

    assert await cache.get(todo.id) is None


async def test_corrupt_entry_is_a_miss() -> None:
    fake = FakeRedis()
    cache = make_cache(fake)
    key = uuid4()
    fake.data[cache.key(key)] = "{not json"

    assert await cache.get(key) is None


async def test_failures_degrade_to_misses_without_raising() -> None:
    fake = FakeRedis()
    cache = make_cache(fake)
    todo = make_todo()
    fake.down = True

    await cache.put(todo)
    await cache.invalidate(todo.id)

    assert await cache.get(todo.id) is None
    assert fake.data == {}
