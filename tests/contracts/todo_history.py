from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.application.errors import ConflictError
from app.application.todos.ports import TodoHistory
from app.domain.todos.model import Todo, TodoEvent

# Millisecond precision: MongoDB stores no finer timestamps.
START = datetime(2026, 1, 1, 12, 0, 0, 123000, tzinfo=UTC)


def events_of_one_todo() -> tuple[TodoEvent, TodoEvent]:
    """Build the creation and completion events of one todo."""
    todo = Todo.create(uuid4(), "History", None, START)
    done = todo.complete(START + timedelta(seconds=1))
    return TodoEvent.of(todo, "todo.created"), TodoEvent.of(done, "todo.completed")


class TodoHistoryContract:
    """Projection behavior shared by every todo history."""

    async def test_events_are_listed_newest_first(self, history: TodoHistory) -> None:
        created, completed = events_of_one_todo()
        await history.add(created)
        await history.add(completed)
        await history.add(events_of_one_todo()[0])

        assert list(await history.page(created.todo_id, 0, 10)) == [completed, created]
        assert list(await history.page(created.todo_id, 1, 10)) == [created]
        assert list(await history.page(created.todo_id, 0, 1)) == [completed]
        assert list(await history.page(uuid4(), 0, 10)) == []

    async def test_replaying_an_event_is_a_no_op(self, history: TodoHistory) -> None:
        created, _ = events_of_one_todo()

        await history.add(created)
        await history.add(created)

        assert list(await history.page(created.todo_id, 0, 10)) == [created]

    async def test_another_event_with_the_same_id_conflicts(self, history: TodoHistory) -> None:
        created, completed = events_of_one_todo()
        await history.add(created)

        with pytest.raises(ConflictError):
            await history.add(replace(completed, event_id=created.event_id))

    async def test_another_event_for_the_same_version_conflicts(
        self,
        history: TodoHistory,
    ) -> None:
        created, _ = events_of_one_todo()
        await history.add(created)

        with pytest.raises(ConflictError):
            await history.add(replace(created, event_id=uuid4()))
