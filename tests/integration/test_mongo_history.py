import os
from collections.abc import AsyncIterator
from typing import Final, cast
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient

from app.adapters.outbound.mongo.todos_history import Document, MongoTodoHistory
from app.application.todos.ports import TodoHistory
from tests.contracts.todo_history import TodoHistoryContract

DSN: Final[str | None] = os.environ.get("APP_MONGODB__DSN")

pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.skipif(
        DSN is None, reason="APP_MONGODB__DSN is not set; MongoDB tests need a server"
    ),
]


class TestMongoTodoHistory(TodoHistoryContract):
    @pytest.fixture
    async def history(self) -> AsyncIterator[TodoHistory]:
        client: AsyncMongoClient[Document] = AsyncMongoClient(
            cast("str", DSN),
            tz_aware=True,
            uuidRepresentation="standard",
            serverSelectionTimeoutMS=5000,
        )
        name = f"test_{uuid4().hex}"
        yield await MongoTodoHistory.create(client[name])
        await client.drop_database(name)
        await client.close()
