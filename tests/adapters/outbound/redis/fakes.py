from types import TracebackType
from typing import Self

from redis.exceptions import ConnectionError as RedisConnectionError


class FakePipeline:
    """Queues reads and replays them against the fake's data."""

    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._queued: list[tuple[str, str]] = []

    async def __aenter__(self) -> Self:
        """Enter the pipeline context."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Leave the pipeline context."""

    def hmget(self, key: str, fields: list[str]) -> None:
        """Queue a hash read."""
        self._queued.append(("hmget", key))

    def get(self, key: str) -> None:
        """Queue a string read."""
        self._queued.append(("get", key))

    async def execute(self) -> list[object]:
        """Return the queued reads or fail when the fake is down."""
        self._redis.check()
        results: list[object] = []
        for command, key in self._queued:
            if command == "hmget":
                hash_ = self._redis.hashes.get(key, {})
                results.append([hash_.get("owner"), hash_.get("status")])
            else:
                results.append(self._redis.data.get(key))
        return results


class FakeRedis:
    """Scripted Redis double: `eval` replays codes, other commands use dictionaries."""

    def __init__(self, *codes: int) -> None:
        self.data: dict[str, str] = {}
        self.hashes: dict[str, dict[str, str]] = {}
        self.codes = list(codes)
        self.evals: list[tuple[str, tuple[str, ...]]] = []
        self.expiry: dict[str, int] = {}
        self.down = False

    def check(self) -> None:
        """Raise like a lost connection when the fake is down."""
        if self.down:
            raise RedisConnectionError("down")

    async def get(self, key: str) -> str | None:
        """Read a string."""
        self.check()
        return self.data.get(key)

    async def set(self, key: str, value: str | bytes, ex: int) -> None:
        """Write a string with an expiry."""
        self.check()
        self.data[key] = value.decode() if isinstance(value, bytes) else value
        self.expiry[key] = ex

    async def delete(self, key: str) -> None:
        """Delete a string."""
        self.check()
        self.data.pop(key, None)

    async def ping(self) -> bool:
        """Answer a ping or fail when down."""
        self.check()
        return True

    async def eval(self, source: str, keys: int, *args: str) -> int:
        """Return the next scripted code and record the call."""
        self.check()
        self.evals.append((source.strip().splitlines()[0], args))
        return self.codes.pop(0)

    def pipeline(self, *, transaction: bool = True) -> FakePipeline:
        """Start a pipeline."""
        return FakePipeline(self)

    async def aclose(self) -> None:
        """Close the fake client."""
