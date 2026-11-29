from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

import pytest
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import ServerSelectionTimeoutError

from app.adapters.outbound.mongo.todos_history import Document, MongoTodoHistory
from app.application.errors import DependencyUnavailableError
from app.application.todos.ports import TodoHistory
from app.domain.todos.model import Todo, TodoEvent
from tests.adapters.outbound.mongo.fakes import FakeCollection, FakeDatabase
from tests.contracts.todo_history import TodoHistoryContract


def history_over(collection: FakeCollection) -> MongoTodoHistory:
    return MongoTodoHistory(cast("AsyncCollection[Document]", collection))


class TestMongoTodoHistory(TodoHistoryContract):
    @pytest.fixture
    def history(self) -> TodoHistory:
        return history_over(FakeCollection())


async def test_create_ensures_unique_indexes() -> None:
    collection = FakeCollection()

    await MongoTodoHistory.create(cast("AsyncDatabase[Document]", FakeDatabase(collection)))

    assert [index.document["key"] for index in collection.indexes] == [
        {"event_id": 1},
        {"todo_id": 1, "version": -1},
    ]
    assert all(index.document["unique"] for index in collection.indexes)


async def test_timestamps_are_truncated_to_milliseconds_so_replays_match() -> None:
    collection = FakeCollection()
    history = history_over(collection)
    at = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=UTC)
    event = TodoEvent.of(Todo.create(uuid4(), "Precise", None, at), "todo.created")

    await history.add(event)
    await history.add(event)

    (document,) = collection.documents
    assert document["occurred_at"] == at.replace(microsecond=123000)
    assert document["schema_version"] == 1
    (stored,) = await history.page(event.todo_id, 0, 10)
    assert stored.occurred_at == at.replace(microsecond=123000)


async def test_outages_mean_unavailable() -> None:
    error = ServerSelectionTimeoutError("no servers")
    collection = FakeCollection(error)
    history = history_over(collection)
    event = TodoEvent.of(Todo.create(uuid4(), "Down", None, datetime.now(UTC)), "todo.created")

    with pytest.raises(DependencyUnavailableError, match="ServerSelectionTimeoutError"):
        await MongoTodoHistory.create(cast("AsyncDatabase[Document]", FakeDatabase(collection)))
    with pytest.raises(DependencyUnavailableError):
        await history.add(event)
    with pytest.raises(DependencyUnavailableError):
        await history.page(event.todo_id, 0, 10)
