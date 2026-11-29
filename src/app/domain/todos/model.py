from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Final, Literal, Self, final
from uuid import UUID, uuid4

from app.domain.errors import InvalidInputError, InvalidStateError

TITLE_MAX_LENGTH: Final[int] = 200
DESCRIPTION_MAX_LENGTH: Final[int] = 2000


class TodoStatus(StrEnum):
    """Lifecycle state of a todo."""

    OPEN = "open"
    DONE = "done"


@final
@dataclass(frozen=True, slots=True)
class Todo:
    """A task to be done; `version` grows with every change for optimistic concurrency."""

    id: UUID
    title: str
    description: str | None
    status: TodoStatus
    version: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def create(cls, todo_id: UUID, title: str, description: str | None, now: datetime) -> Self:
        """Validate and normalize a new open todo at version 1."""
        title = title.strip()
        if not 1 <= len(title) <= TITLE_MAX_LENGTH:
            raise InvalidInputError(f"Title must contain 1 to {TITLE_MAX_LENGTH} characters")
        if description is not None and len(description) > DESCRIPTION_MAX_LENGTH:
            message = f"Description must contain at most {DESCRIPTION_MAX_LENGTH} characters"
            raise InvalidInputError(message)
        return cls(todo_id, title, description, TodoStatus.OPEN, 1, now, now)

    def complete(self, now: datetime) -> Todo:
        """Return the completed todo at the next version."""
        if self.status is not TodoStatus.OPEN:
            raise InvalidStateError(f"Cannot complete a {self.status} todo")
        return replace(self, status=TodoStatus.DONE, version=self.version + 1, updated_at=now)

    def matches(self, other: Todo) -> bool:
        """Check whether another creation request carries the same content."""
        return (self.title, self.description) == (other.title, other.description)


type TodoEventType = Literal["todo.created", "todo.completed"]


@final
@dataclass(frozen=True, slots=True)
class TodoEvent:
    """A change of one todo version, recorded in the same transaction as the change."""

    event_id: UUID
    todo_id: UUID
    version: int
    occurred_at: datetime
    type: TodoEventType
    status: TodoStatus

    @classmethod
    def of(cls, todo: Todo, event_type: TodoEventType) -> Self:
        """Describe the current version of a todo."""
        return cls(uuid4(), todo.id, todo.version, todo.updated_at, event_type, todo.status)
