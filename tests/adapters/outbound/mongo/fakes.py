from collections.abc import Mapping, Sequence
from typing import Self

from pymongo import IndexModel
from pymongo.errors import DuplicateKeyError, PyMongoError

type Document = dict[str, object]

UNIQUE_KEYS: tuple[tuple[str, ...], ...] = (("event_id",), ("todo_id", "version"))


def matches(document: Document, query: Mapping[str, object]) -> bool:
    """Evaluate the equality and `$or` queries the history adapter uses."""
    alternatives = query.get("$or")
    if isinstance(alternatives, list):
        return any(matches(document, alternative) for alternative in alternatives)
    return all(document.get(field) == value for field, value in query.items())


class FakeCursor:
    """Cursor over a snapshot of documents."""

    def __init__(self, documents: list[Document], error: PyMongoError | None) -> None:
        self._documents = documents
        self._error = error

    def sort(self, field: str, direction: int) -> Self:
        """Order by one numeric field."""
        self._documents.sort(key=lambda document: int(str(document[field])), reverse=direction < 0)
        return self

    def skip(self, count: int) -> Self:
        """Drop leading documents."""
        self._documents = self._documents[count:]
        return self

    def limit(self, count: int) -> Self:
        """Keep leading documents."""
        self._documents = self._documents[:count]
        return self

    async def to_list(self) -> list[Document]:
        """Return the documents or fail like an unreachable server."""
        if self._error is not None:
            raise self._error
        return [dict(document) for document in self._documents]


class FakeCollection:
    """Enough of a MongoDB collection for the history's unique-index rules."""

    def __init__(self, error: PyMongoError | None = None) -> None:
        self.documents: list[Document] = []
        self.indexes: list[IndexModel] = []
        self.error = error

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    async def create_indexes(self, indexes: Sequence[IndexModel]) -> None:
        """Record the index definitions."""
        self._check()
        self.indexes.extend(indexes)

    async def insert_one(self, document: Document) -> None:
        """Insert unless a unique key is taken."""
        self._check()
        for keys in UNIQUE_KEYS:
            if any(all(d[key] == document[key] for key in keys) for d in self.documents):
                raise DuplicateKeyError("duplicate key")
        self.documents.append(dict(document))

    async def find_one(
        self,
        query: Mapping[str, object],
        projection: Mapping[str, object],
    ) -> Document | None:
        """Return a copy of the first matching document."""
        self._check()
        return next((dict(d) for d in self.documents if matches(d, query)), None)

    def find(self, query: Mapping[str, object], projection: Mapping[str, object]) -> FakeCursor:
        """Return a cursor over the matching documents."""
        return FakeCursor([d for d in self.documents if matches(d, query)], self.error)


class FakeDatabase:
    """Database whose collections are one fake collection."""

    def __init__(self, collection: FakeCollection) -> None:
        self.collection = collection

    def __getitem__(self, name: str) -> FakeCollection:
        """Return the fake collection."""
        return self.collection
