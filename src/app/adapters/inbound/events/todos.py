from typing import Final

from dishka import AsyncContainer

from app.adapters.inbound.events.consumer import EventHandler
from app.adapters.wire.todos import TodoEventData
from app.application.todos.use_cases import RecordHistory

HISTORY_CONSUMER: Final[str] = "todo-history"


def history_handler(container: AsyncContainer) -> EventHandler:
    """Record each todo event in the history, in a request scope of its own."""

    async def handle(body: bytes) -> None:
        event = TodoEventData.model_validate_json(body).to_domain()
        async with container() as scope:
            record = await scope.get(RecordHistory)
            await record(event)

    return handle
