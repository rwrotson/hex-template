from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.adapters.wire.todos import TodoEventData
from app.domain.todos.model import Todo, TodoEvent

NOW = datetime(2026, 1, 1, 12, 30, tzinfo=UTC)


@pytest.fixture
def event() -> TodoEvent:
    return TodoEvent.of(Todo.create(uuid4(), "Wire", None, NOW), "todo.created")


def test_contract_round_trips_through_json(event: TodoEvent) -> None:
    data = TodoEventData.from_domain(event)

    parsed = TodoEventData.model_validate_json(data.model_dump_json())

    assert parsed.schema_version == 1
    assert parsed.to_domain() == event


def test_contract_rejects_unknown_fields_and_versions(event: TodoEvent) -> None:
    payload = TodoEventData.from_domain(event).model_dump(mode="json")

    with pytest.raises(ValidationError):
        TodoEventData.model_validate({**payload, "extra": True})
    with pytest.raises(ValidationError):
        TodoEventData.model_validate({**payload, "schema_version": 2})
    with pytest.raises(ValidationError):
        TodoEventData.model_validate({**payload, "occurred_at": "2026-01-01T00:00:00"})
    with pytest.raises(ValidationError):
        TodoEventData.model_validate_json(b"not json")
