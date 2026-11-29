from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, final
from uuid import UUID

from app.application.errors import ConflictError, NotFoundError
from app.application.ports import Job
from app.application.todos.ports import (
    TodoCache,
    TodoHistory,
    TodoSummaryJobs,
    TodoUnitOfWork,
)
from app.domain.errors import InvalidInputError
from app.domain.todos.model import Todo, TodoEvent, TodoStatus

MAX_PAGE_SIZE: Final[int] = 100


def check_page(offset: int, limit: int) -> None:
    """Reject an offset or page size outside the supported range."""
    if offset < 0 or not 1 <= limit <= MAX_PAGE_SIZE:
        raise InvalidInputError(f"Offset must be >= 0 and limit 1 to {MAX_PAGE_SIZE}")


@final
class TodoNotFoundError(NotFoundError):
    """Identify a todo requested by ID that does not exist."""

    def __init__(self, todo_id: UUID) -> None:
        self.todo_id = todo_id
        super().__init__(f"Todo {todo_id} was not found")


@final
class TodoIdConflictError(ConflictError):
    """Reject a creation request whose ID belongs to a todo with different content."""

    def __init__(self, todo_id: UUID) -> None:
        self.todo_id = todo_id
        super().__init__(f"Todo {todo_id} already exists with different content")


@final
class TodoVersionConflictError(ConflictError):
    """Reject a change based on a version that is no longer current."""

    def __init__(self, todo_id: UUID, expected_version: int) -> None:
        self.todo_id = todo_id
        self.expected_version = expected_version
        super().__init__(f"Todo {todo_id} is no longer at version {expected_version}")


@final
@dataclass(frozen=True, slots=True)
class CreateTodo:
    """Create a todo idempotently: a retry with the same ID and content returns the stored one."""

    unit_of_work: TodoUnitOfWork

    async def __call__(
        self,
        todo_id: UUID,
        title: str,
        description: str | None,
    ) -> tuple[Todo, bool]:
        """Return the todo and whether this call created it."""
        todo = Todo.create(todo_id, title, description, datetime.now(UTC))
        async with self.unit_of_work as unit_of_work:
            if await unit_of_work.todos.insert(todo):
                await unit_of_work.add_event(TodoEvent.of(todo, "todo.created"))
                await unit_of_work.commit()
                return todo, True
            existing = await unit_of_work.todos.get(todo_id)

        if existing is None or not existing.matches(todo):
            raise TodoIdConflictError(todo_id)
        return existing, False


@final
@dataclass(frozen=True, slots=True)
class CompleteTodo:
    """Complete an open todo if it is still at the version the caller saw."""

    unit_of_work: TodoUnitOfWork
    cache: TodoCache

    async def __call__(self, todo_id: UUID, expected_version: int) -> Todo:
        """Return the completed todo."""
        async with self.unit_of_work as unit_of_work:
            current = await unit_of_work.todos.get(todo_id)
            if current is None:
                raise TodoNotFoundError(todo_id)
            if current.version != expected_version:
                raise TodoVersionConflictError(todo_id, expected_version)

            todo = current.complete(datetime.now(UTC))
            if not await unit_of_work.todos.replace(todo, expected_version):
                raise TodoVersionConflictError(todo_id, expected_version)
            await unit_of_work.add_event(TodoEvent.of(todo, "todo.completed"))
            await unit_of_work.commit()

        await self.cache.invalidate(todo_id)
        return todo


@final
@dataclass(frozen=True, slots=True)
class GetTodo:
    """Read one todo through the cache."""

    unit_of_work: TodoUnitOfWork
    cache: TodoCache

    async def __call__(self, todo_id: UUID) -> Todo:
        """Return the todo or raise `TodoNotFoundError`."""
        if (cached := await self.cache.get(todo_id)) is not None:
            return cached

        async with self.unit_of_work as unit_of_work:
            todo = await unit_of_work.todos.get(todo_id)
        if todo is None:
            raise TodoNotFoundError(todo_id)

        await self.cache.put(todo)
        return todo


@final
@dataclass(frozen=True, slots=True)
class ListTodos:
    """List todos in creation order, fetching one extra item to signal a further page."""

    unit_of_work: TodoUnitOfWork

    async def __call__(self, status: TodoStatus | None, offset: int, limit: int) -> Sequence[Todo]:
        """Return up to `limit + 1` todos starting at `offset`."""
        check_page(offset, limit)
        async with self.unit_of_work as unit_of_work:
            return await unit_of_work.todos.page(status, offset, limit + 1)


@final
@dataclass(frozen=True, slots=True)
class GetHistory:
    """List the recorded events of an existing todo, fetching one extra item."""

    unit_of_work: TodoUnitOfWork
    history: TodoHistory

    async def __call__(self, todo_id: UUID, offset: int, limit: int) -> Sequence[TodoEvent]:
        """Return up to `limit + 1` events, newest first, or raise `TodoNotFoundError`."""
        check_page(offset, limit)
        async with self.unit_of_work as unit_of_work:
            todo = await unit_of_work.todos.get(todo_id)
        if todo is None:
            raise TodoNotFoundError(todo_id)
        return await self.history.page(todo_id, offset, limit + 1)


@final
@dataclass(frozen=True, slots=True)
class RecordHistory:
    """Project a consumed todo event into the history."""

    history: TodoHistory

    async def __call__(self, event: TodoEvent) -> None:
        """Record the event idempotently."""
        await self.history.add(event)


@final
@dataclass(frozen=True, slots=True)
class BuildSummary:
    """Count todos by status; runs as a background job."""

    unit_of_work: TodoUnitOfWork

    async def __call__(self) -> dict[str, int]:
        """Return the number of todos for every status."""
        async with self.unit_of_work as unit_of_work:
            counts = await unit_of_work.todos.counts()
        return {status.value: counts.get(status, 0) for status in TodoStatus}


@final
@dataclass(frozen=True, slots=True)
class RequestSummary:
    """Start a summary job once per client-chosen job ID."""

    jobs: TodoSummaryJobs

    async def __call__(self, job_id: UUID, owner: str) -> Job:
        """Return the state of the requested job."""
        return await self.jobs.request(job_id, owner)


@final
@dataclass(frozen=True, slots=True)
class GetSummary:
    """Read a summary job of its owner."""

    jobs: TodoSummaryJobs

    async def __call__(self, job_id: UUID, owner: str) -> Job:
        """Return the job state and result."""
        return await self.jobs.get(job_id, owner)
