import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import NewType, final

from app.core.metrics import DEPENDENCY_AVAILABLE


@final
@dataclass(frozen=True, slots=True)
class DependencyCheck:
    """A named probe of one external dependency; any exception means unavailable."""

    name: str
    probe: Callable[[], Awaitable[object]]


ReadinessChecks = NewType("ReadinessChecks", tuple[DependencyCheck, ...])


@final
class Readiness:
    """Run dependency checks concurrently with a timeout and reuse a recent result."""

    def __init__(self, checks: Sequence[DependencyCheck], timeout: float, cache_ttl: float) -> None:
        self._checks = tuple(checks)
        self._timeout = timeout
        self._cache_ttl = cache_ttl
        self._lock = asyncio.Lock()
        self._result: dict[str, str] | None = None
        self._checked_at = 0.0
        for check in self._checks:
            DEPENDENCY_AVAILABLE.labels(dependency=check.name).set(0)

    async def _run(self, check: DependencyCheck) -> tuple[str, str]:
        try:
            async with asyncio.timeout(self._timeout):
                await check.probe()
        except Exception:  # noqa: BLE001 - every probe failure means unavailable
            DEPENDENCY_AVAILABLE.labels(dependency=check.name).set(0)
            return check.name, "unavailable"
        DEPENDENCY_AVAILABLE.labels(dependency=check.name).set(1)
        return check.name, "ok"

    async def status(self) -> dict[str, str]:
        """Return `ok` or `unavailable` for every check by name."""
        async with self._lock:
            now = time.monotonic()
            fresh = now - self._checked_at < self._cache_ttl
            if self._result is None or not fresh:
                self._result = dict(await asyncio.gather(*map(self._run, self._checks)))
                self._checked_at = now
            return dict(self._result)

    def close(self) -> None:
        """Remove the availability series of this instance's checks."""
        for check in self._checks:
            DEPENDENCY_AVAILABLE.remove(check.name)
