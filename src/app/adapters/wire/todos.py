from dataclasses import asdict
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.domain.todos.model import TodoEvent, TodoEventType, TodoStatus


class TodoEventData(BaseModel):
    """Published contract of todo events; bump `schema_version` on a breaking change."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    todo_id: UUID
    version: int = Field(ge=1)
    occurred_at: AwareDatetime
    type: TodoEventType
    status: TodoStatus
    schema_version: Literal[1] = 1

    @classmethod
    def from_domain(cls, event: TodoEvent) -> Self:
        """Describe a domain event."""
        return cls.model_validate(asdict(event))

    def to_domain(self) -> TodoEvent:
        """Rebuild the domain event."""
        return TodoEvent(
            self.event_id,
            self.todo_id,
            self.version,
            self.occurred_at,
            self.type,
            self.status,
        )
