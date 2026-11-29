from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.adapters.outbound.memory.todos import MemoryTodoStore, MemoryTodoUnitOfWork
from app.domain.todos.model import Todo, TodoEvent
from tests.contracts.todo_unit_of_work import TodoUnitOfWorkContract, UnitOfWorkFactory


class TestMemoryTodoUnitOfWork(TodoUnitOfWorkContract):
    @pytest.fixture
    def unit_of_work_factory(self) -> UnitOfWorkFactory:
        store = MemoryTodoStore()
        return lambda: MemoryTodoUnitOfWork(store)


async def test_events_reach_the_store_only_on_commit() -> None:
    store = MemoryTodoStore()
    todo = Todo.create(uuid4(), "Todo", None, datetime.now(UTC))
    event = TodoEvent.of(todo, "todo.created")

    async with MemoryTodoUnitOfWork(store) as unit_of_work:
        await unit_of_work.add_event(event)
    assert store.events == []

    async with MemoryTodoUnitOfWork(store) as unit_of_work:
        await unit_of_work.add_event(event)
        await unit_of_work.commit()
    assert store.events == [event]
