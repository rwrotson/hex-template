from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.application.todos.ports import TodoUnitOfWork
from app.domain.todos.model import Todo, TodoStatus

type UnitOfWorkFactory = Callable[[], TodoUnitOfWork]

START = datetime(2026, 1, 1, tzinfo=UTC)


def make_todo(title: str = "Todo", minutes: int = 0) -> Todo:
    """Build an open todo created `minutes` after a fixed start."""
    return Todo.create(uuid4(), title, None, START + timedelta(minutes=minutes))


async def commit(factory: UnitOfWorkFactory, *todos: Todo) -> None:
    """Insert and commit todos in one unit of work."""
    async with factory() as unit_of_work:
        for todo in todos:
            assert await unit_of_work.todos.insert(todo)
        await unit_of_work.commit()


class TodoUnitOfWorkContract:
    """Transaction and repository behavior shared by every todo unit of work."""

    async def test_committed_todo_is_visible_to_a_new_unit_of_work(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()
        await commit(unit_of_work_factory, todo)

        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.get(todo.id) == todo

    async def test_staged_todo_is_visible_before_commit(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()
        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.insert(todo)
            assert await unit_of_work.todos.get(todo.id) == todo

    async def test_uncommitted_changes_are_discarded(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()
        async with unit_of_work_factory() as unit_of_work:
            await unit_of_work.todos.insert(todo)

        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.get(todo.id) is None

    async def test_failed_block_discards_changes(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()

        async def fail_after_insert() -> None:
            async with unit_of_work_factory() as unit_of_work:
                await unit_of_work.todos.insert(todo)
                raise RuntimeError("use case failed")

        with pytest.raises(RuntimeError, match="use case failed"):
            await fail_after_insert()

        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.get(todo.id) is None

    async def test_insert_of_an_existing_id_is_refused(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()
        await commit(unit_of_work_factory, todo)

        async with unit_of_work_factory() as unit_of_work:
            assert not await unit_of_work.todos.insert(replace(todo, title="Other"))
            assert await unit_of_work.todos.get(todo.id) == todo

    async def test_replace_requires_the_expected_version(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        todo = make_todo()
        await commit(unit_of_work_factory, todo)
        done = todo.complete(START)

        async with unit_of_work_factory() as unit_of_work:
            assert not await unit_of_work.todos.replace(done, 2)
            assert not await unit_of_work.todos.replace(make_todo(), 1)
            assert await unit_of_work.todos.replace(done, 1)
            await unit_of_work.commit()

        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.get(todo.id) == done

    async def test_page_filters_and_orders_by_creation(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
    ) -> None:
        first, second, third = (make_todo(title, minutes) for minutes, title in enumerate("abc"))
        await commit(unit_of_work_factory, third, first, second)

        async with unit_of_work_factory() as unit_of_work:
            assert await unit_of_work.todos.replace(second.complete(START), 1)
            await unit_of_work.commit()

        async with unit_of_work_factory() as unit_of_work:
            everything = await unit_of_work.todos.page(None, 0, 10)
            open_todos = await unit_of_work.todos.page(TodoStatus.OPEN, 0, 10)
            window = await unit_of_work.todos.page(None, 1, 1)

        assert [todo.title for todo in everything] == ["a", "b", "c"]
        assert [todo.title for todo in open_todos] == ["a", "c"]
        assert [todo.title for todo in window] == ["b"]

    async def test_counts_group_by_status(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        first, second = make_todo(), make_todo()
        await commit(unit_of_work_factory, first, second)

        async with unit_of_work_factory() as unit_of_work:
            await unit_of_work.todos.replace(first.complete(START), 1)
            await unit_of_work.commit()

        async with unit_of_work_factory() as unit_of_work:
            counts = await unit_of_work.todos.counts()

        assert counts == {TodoStatus.OPEN: 1, TodoStatus.DONE: 1}
