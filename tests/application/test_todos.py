from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.adapters.outbound.memory.jobs import InlineJobs
from app.adapters.outbound.memory.todos import MemoryTodoStore, MemoryTodoUnitOfWork
from app.application.errors import NotFoundError
from app.application.todos.ports import TodoHistory
from app.application.todos.use_cases import (
    BuildSummary,
    CompleteTodo,
    CreateTodo,
    GetHistory,
    GetSummary,
    GetTodo,
    ListTodos,
    RecordHistory,
    RequestSummary,
    TodoIdConflictError,
    TodoNotFoundError,
    TodoVersionConflictError,
)
from app.domain.errors import InvalidInputError, InvalidStateError
from app.domain.todos.model import TodoStatus
from tests.contracts.todo_history import TodoHistoryContract
from tests.fakes import MemoryHistory, RecordingCache


@pytest.fixture
def store() -> MemoryTodoStore:
    return MemoryTodoStore()


@pytest.fixture
def cache() -> RecordingCache:
    return RecordingCache()


async def test_create_commits_the_todo_and_its_event(store: MemoryTodoStore) -> None:
    todo_id = uuid4()

    todo, created = await CreateTodo(MemoryTodoUnitOfWork(store))(todo_id, "Todo", None)

    assert created
    assert store.todos == {todo_id: todo}
    assert [(event.type, event.version) for event in store.events] == [("todo.created", 1)]


async def test_create_retry_returns_the_stored_todo(store: MemoryTodoStore) -> None:
    create = CreateTodo(MemoryTodoUnitOfWork(store))
    todo_id = uuid4()
    first, _ = await create(todo_id, "Todo", "details")

    again, created = await create(todo_id, " Todo ", "details")

    assert not created
    assert again == first
    assert len(store.events) == 1


async def test_create_with_a_taken_id_and_other_content_conflicts(store: MemoryTodoStore) -> None:
    create = CreateTodo(MemoryTodoUnitOfWork(store))
    todo_id = uuid4()
    await create(todo_id, "Todo", None)

    with pytest.raises(TodoIdConflictError):
        await create(todo_id, "Other", None)


async def test_complete_checks_the_version_and_invalidates_the_cache(
    store: MemoryTodoStore,
    cache: RecordingCache,
) -> None:
    todo, _ = await CreateTodo(MemoryTodoUnitOfWork(store))(uuid4(), "Todo", None)
    complete = CompleteTodo(MemoryTodoUnitOfWork(store), cache)

    with pytest.raises(TodoVersionConflictError):
        await complete(todo.id, 2)
    done = await complete(todo.id, 1)

    assert (done.status, done.version) == (TodoStatus.DONE, 2)
    assert store.todos[todo.id] == done
    assert [event.type for event in store.events] == ["todo.created", "todo.completed"]
    assert cache.invalidated == [todo.id]
    with pytest.raises(InvalidStateError):
        await complete(todo.id, 2)


async def test_complete_missing_todo_is_not_found(cache: RecordingCache) -> None:
    with pytest.raises(TodoNotFoundError):
        await CompleteTodo(MemoryTodoUnitOfWork(MemoryTodoStore()), cache)(uuid4(), 1)


async def test_complete_fails_when_a_concurrent_change_wins(
    store: MemoryTodoStore,
    cache: RecordingCache,
) -> None:
    todo, _ = await CreateTodo(MemoryTodoUnitOfWork(store))(uuid4(), "Todo", None)
    unit_of_work = MemoryTodoUnitOfWork(store)
    unit_of_work.todos.replace = AsyncMock(return_value=False)  # type: ignore[method-assign]

    with pytest.raises(TodoVersionConflictError):
        await CompleteTodo(unit_of_work, cache)(todo.id, 1)

    assert store.todos[todo.id] == todo
    assert cache.invalidated == []


async def test_get_reads_through_the_cache(store: MemoryTodoStore, cache: RecordingCache) -> None:
    todo, _ = await CreateTodo(MemoryTodoUnitOfWork(store))(uuid4(), "Todo", None)
    get = GetTodo(MemoryTodoUnitOfWork(store), cache)

    assert await get(todo.id) == todo
    store.todos.clear()

    assert await get(todo.id) == todo
    with pytest.raises(TodoNotFoundError):
        await get(uuid4())


async def test_list_fetches_one_extra_item(store: MemoryTodoStore) -> None:
    create = CreateTodo(MemoryTodoUnitOfWork(store))
    for title in ("a", "b", "c"):
        await create(uuid4(), title, None)

    todos = await ListTodos(MemoryTodoUnitOfWork(store))(None, 0, 2)

    assert [todo.title for todo in todos] == ["a", "b", "c"]


@pytest.mark.parametrize(("offset", "limit"), [(-1, 10), (0, 0), (0, 101)])
async def test_list_rejects_invalid_pages(offset: int, limit: int) -> None:
    with pytest.raises(InvalidInputError):
        await ListTodos(MemoryTodoUnitOfWork(MemoryTodoStore()))(None, offset, limit)


async def test_summary_counts_every_status(store: MemoryTodoStore, cache: RecordingCache) -> None:
    created = [await CreateTodo(MemoryTodoUnitOfWork(store))(uuid4(), "Todo", None) for _ in "ab"]
    await CompleteTodo(MemoryTodoUnitOfWork(store), cache)(created[0][0].id, 1)

    assert await BuildSummary(MemoryTodoUnitOfWork(store))() == {"open": 1, "done": 1}
    assert await BuildSummary(MemoryTodoUnitOfWork(MemoryTodoStore()))() == {"open": 0, "done": 0}


async def test_summary_jobs_are_scoped_to_their_owner(store: MemoryTodoStore) -> None:
    jobs = InlineJobs(BuildSummary(MemoryTodoUnitOfWork(store)))
    job_id = uuid4()

    requested = await RequestSummary(jobs)(job_id, "alice")

    assert requested.status == "succeeded"
    assert await GetSummary(jobs)(job_id, "alice") == requested
    with pytest.raises(NotFoundError):
        await GetSummary(jobs)(job_id, "bob")


class TestMemoryHistory(TodoHistoryContract):
    @pytest.fixture
    def history(self) -> TodoHistory:
        return MemoryHistory()


async def test_history_records_events_and_lists_one_extra(store: MemoryTodoStore) -> None:
    history = MemoryHistory()
    todo, _ = await CreateTodo(MemoryTodoUnitOfWork(store))(uuid4(), "Todo", None)
    await CompleteTodo(MemoryTodoUnitOfWork(store), RecordingCache())(todo.id, 1)
    for event in store.events:
        await RecordHistory(history)(event)

    events = await GetHistory(MemoryTodoUnitOfWork(store), history)(todo.id, 0, 1)

    assert [event.version for event in events] == [2, 1]


async def test_history_of_a_missing_todo_is_not_found(store: MemoryTodoStore) -> None:
    get_history = GetHistory(MemoryTodoUnitOfWork(store), MemoryHistory())

    with pytest.raises(TodoNotFoundError):
        await get_history(uuid4(), 0, 10)
    with pytest.raises(InvalidInputError):
        await get_history(uuid4(), -1, 10)
