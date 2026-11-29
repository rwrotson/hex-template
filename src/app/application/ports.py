from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Literal, Protocol, Self, final
from uuid import UUID

type JsonValue = str | int | float | bool | Sequence[JsonValue] | Mapping[str, JsonValue] | None
type JobStatus = Literal["queued", "running", "succeeded", "failed"]


class UnitOfWork(Protocol):
    """A transaction; feature ports add their repositories and event staging."""

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Discard changes that were not committed."""
        ...

    async def commit(self) -> None:
        """Persist the changes made in this unit of work."""
        ...


@final
@dataclass(frozen=True, slots=True)
class Job:
    """State of a background job addressed by a client-chosen UUID."""

    id: UUID
    status: JobStatus
    result: JsonValue = None


class Jobs(Protocol):
    """Background jobs owned by the subject that requested them."""

    async def request(self, job_id: UUID, owner: str) -> Job:
        """Start a job once per ID; a retry by the same owner returns its current state."""
        ...

    async def get(self, job_id: UUID, owner: str) -> Job:
        """Return a job of this owner or raise `NotFoundError`."""
        ...


class Cache[K, V](Protocol):
    """Read-through cache of values addressed by key."""

    async def get(self, key: K) -> V | None:
        """Return a cached value, if any."""
        ...

    async def put(self, value: V) -> None:
        """Cache a value read from its source of truth."""
        ...

    async def invalidate(self, key: K) -> None:
        """Drop a cached value after it changed."""
        ...
