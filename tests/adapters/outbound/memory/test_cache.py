from uuid import UUID, uuid4

from app.adapters.outbound.memory.cache import NullCache


async def test_null_cache_stores_nothing() -> None:
    cache = NullCache[UUID, str]()
    key = uuid4()

    await cache.put("value")
    await cache.invalidate(key)

    assert await cache.get(key) is None
