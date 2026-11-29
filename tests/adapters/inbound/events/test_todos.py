from datetime import UTC, datetime
from uuid import uuid4

import pytest
from dishka import Provider, Scope, make_async_container, provide
from pydantic import ValidationError

from app.adapters.inbound.events.todos import history_handler
from app.adapters.wire.todos import TodoEventData
from app.application.todos.ports import TodoHistory
from app.application.todos.use_cases import RecordHistory
from app.domain.todos.model import Todo, TodoEvent
from tests.fakes import MemoryHistory


async def test_history_handler_records_the_event_in_a_request_scope() -> None:
    history = MemoryHistory()

    class HistoryProvider(Provider):
        record = provide(RecordHistory, scope=Scope.REQUEST)

        @provide(scope=Scope.APP)
        def history(self) -> TodoHistory:
            return history

    container = make_async_container(HistoryProvider())
    handle = history_handler(container)
    event = TodoEvent.of(Todo.create(uuid4(), "Event", None, datetime.now(UTC)), "todo.created")

    await handle(TodoEventData.from_domain(event).model_dump_json().encode())

    assert history.events == [event]
    with pytest.raises(ValidationError):
        await handle(b'{"event_id": "not a uuid"}')
    await container.close()
