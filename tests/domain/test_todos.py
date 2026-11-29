from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.errors import InvalidInputError, InvalidStateError
from app.domain.todos.model import (
    DESCRIPTION_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    Todo,
    TodoEvent,
    TodoStatus,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_create_normalizes_title_and_starts_open() -> None:
    todo = Todo.create(uuid4(), "  Write tests ", None, NOW)

    assert (todo.title, todo.status, todo.version) == ("Write tests", TodoStatus.OPEN, 1)
    assert todo.created_at == todo.updated_at == NOW


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("   ", None),
        ("x" * (TITLE_MAX_LENGTH + 1), None),
        ("Title", "x" * (DESCRIPTION_MAX_LENGTH + 1)),
    ],
)
def test_create_rejects_invalid_input(title: str, description: str | None) -> None:
    with pytest.raises(InvalidInputError):
        Todo.create(uuid4(), title, description, NOW)


def test_complete_advances_the_version_once() -> None:
    later = NOW + timedelta(minutes=1)

    done = Todo.create(uuid4(), "Todo", None, NOW).complete(later)

    assert (done.status, done.version, done.updated_at) == (TodoStatus.DONE, 2, later)
    with pytest.raises(InvalidStateError, match="done"):
        done.complete(later)


def test_matches_compares_content_only() -> None:
    todo = Todo.create(uuid4(), "Todo", "details", NOW)

    assert todo.matches(Todo.create(uuid4(), " Todo", "details", NOW + timedelta(days=1)))
    assert not todo.matches(Todo.create(todo.id, "Todo", None, NOW))


def test_event_describes_the_current_version() -> None:
    done = Todo.create(uuid4(), "Todo", None, NOW).complete(NOW)

    event = TodoEvent.of(done, "todo.completed")

    assert (event.todo_id, event.version, event.status) == (done.id, 2, TodoStatus.DONE)
    assert event.occurred_at == done.updated_at
    assert event.event_id != TodoEvent.of(done, "todo.completed").event_id
