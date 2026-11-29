from collections.abc import Sequence
from typing import Final, Self, final, override
from uuid import UUID

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.adapters.wire.todos import TodoEventData
from app.application.errors import ConflictError, DependencyUnavailableError
from app.application.todos.ports import TodoHistory
from app.core.metrics import observe_database_operation
from app.domain.todos.model import TodoEvent

BACKEND: Final[str] = "mongodb"
COLLECTION: Final[str] = "todo_history"

type Document = dict[str, object]


def unavailable(error: PyMongoError) -> DependencyUnavailableError:
    """Describe a MongoDB failure as an unavailable dependency."""
    return DependencyUnavailableError(f"Todo history is unavailable: {type(error).__name__}")


def document_of(event: TodoEvent) -> Document:
    """Store the published contract; MongoDB keeps milliseconds, so a replay compares equal."""
    data = TodoEventData.from_domain(event)
    at = data.occurred_at
    return data.model_copy(
        update={"occurred_at": at.replace(microsecond=at.microsecond // 1000 * 1000)}
    ).model_dump()


@final
class MongoTodoHistory(TodoHistory):
    """Idempotent projection: unique indexes on the event ID and on todo ID plus version."""

    def __init__(self, collection: AsyncCollection[Document]) -> None:
        self._collection = collection

    @classmethod
    async def create(cls, database: AsyncDatabase[Document]) -> Self:
        """Open the collection and ensure its unique indexes."""
        collection = database[COLLECTION]
        indexes = [
            IndexModel([("event_id", ASCENDING)], unique=True),
            IndexModel([("todo_id", ASCENDING), ("version", DESCENDING)], unique=True),
        ]
        try:
            async with observe_database_operation(BACKEND, "todo_history.indexes"):
                await collection.create_indexes(indexes)
        except PyMongoError as error:
            raise unavailable(error) from error
        return cls(collection)

    @override
    async def add(self, event: TodoEvent) -> None:
        """Insert the event; an identical stored event makes this a no-op."""
        document = document_of(event)
        try:
            async with observe_database_operation(BACKEND, "todo_history.add"):
                try:
                    await self._collection.insert_one(dict(document))
                except DuplicateKeyError:
                    existing = await self._collection.find_one(
                        {
                            "$or": [
                                {"event_id": event.event_id},
                                {"todo_id": event.todo_id, "version": event.version},
                            ]
                        },
                        {"_id": 0},
                    )
                    if existing != document:
                        message = f"Another event exists for todo {event.todo_id}"
                        raise ConflictError(f"{message} version {event.version}") from None
        except PyMongoError as error:
            raise unavailable(error) from error

    @override
    async def page(self, todo_id: UUID, offset: int, limit: int) -> Sequence[TodoEvent]:
        """Return the events of one todo, newest version first."""
        cursor = (
            self._collection.find({"todo_id": todo_id}, {"_id": 0})
            .sort("version", DESCENDING)
            .skip(offset)
            .limit(limit)
        )
        try:
            async with observe_database_operation(BACKEND, "todo_history.page"):
                documents = await cursor.to_list()
        except PyMongoError as error:
            raise unavailable(error) from error
        return [TodoEventData.model_validate(document).to_domain() for document in documents]
