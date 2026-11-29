import asyncio
from unittest.mock import AsyncMock

from prometheus_client import REGISTRY

from app.bootstrap.readiness import DependencyCheck, Readiness


def gauge(name: str) -> float | None:
    """Read the availability gauge of one dependency."""
    return REGISTRY.get_sample_value("app_dependency_available", {"dependency": name})


async def test_checks_report_ok_or_unavailable() -> None:
    async def hang() -> None:
        await asyncio.Event().wait()

    readiness = Readiness(
        [
            DependencyCheck("ready-ok", AsyncMock()),
            DependencyCheck("ready-broken", AsyncMock(side_effect=OSError("down"))),
            DependencyCheck("ready-slow", hang),
        ],
        timeout=0.01,
        cache_ttl=0,
    )
    assert gauge("ready-ok") == 0

    status = await readiness.status()

    assert status == {"ready-ok": "ok", "ready-broken": "unavailable", "ready-slow": "unavailable"}
    assert (gauge("ready-ok"), gauge("ready-broken")) == (1, 0)

    readiness.close()
    assert gauge("ready-ok") is None


async def test_recent_result_is_reused() -> None:
    probe = AsyncMock()
    cached = Readiness([DependencyCheck("ready-cached", probe)], timeout=1, cache_ttl=60)
    uncached = Readiness([DependencyCheck("ready-uncached", probe)], timeout=1, cache_ttl=0)

    await cached.status()
    await cached.status()
    await uncached.status()
    await uncached.status()

    assert probe.await_count == 3
    cached.close()
    uncached.close()


async def test_no_checks_means_ready() -> None:
    assert await Readiness((), timeout=1, cache_ttl=0).status() == {}
