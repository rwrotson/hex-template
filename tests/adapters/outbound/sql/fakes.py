from collections.abc import Iterator, Sequence

from sqlalchemy import ClauseElement


class FakeResult:
    """Scripted statement result."""

    def __init__(self, rows: Sequence[object] = ()) -> None:
        self._rows = list(rows)

    def scalar_one_or_none(self) -> object | None:
        """Return the first value, if any."""
        return self._rows[0] if self._rows else None

    def __iter__(self) -> Iterator[object]:
        """Iterate the scripted rows."""
        return iter(self._rows)


class FakeSession:
    """Async session double that records calls and statements and replays scripted results."""

    def __init__(self, *results: Sequence[object]) -> None:
        self.calls: list[str] = []
        self.statements: list[ClauseElement] = []
        self.added: list[object] = []
        self._results = list(results)
        self._active = False

    def _next(self) -> Sequence[object]:
        return self._results.pop(0) if self._results else []

    async def begin(self) -> None:
        """Start a transaction."""
        self.calls.append("begin")
        self._active = True

    def in_transaction(self) -> bool:
        """Report whether a transaction is open."""
        return self._active

    async def commit(self) -> None:
        """End the transaction."""
        self.calls.append("commit")
        self._active = False

    async def rollback(self) -> None:
        """Discard the transaction."""
        self.calls.append("rollback")
        self._active = False

    def add(self, row: object) -> None:
        """Record an added row."""
        self.added.append(row)

    async def execute(self, statement: ClauseElement) -> FakeResult:
        """Record a statement and return the next scripted result."""
        self.statements.append(statement)
        return FakeResult(self._next())

    async def scalar(self, statement: ClauseElement) -> object | None:
        """Record a statement and return the next scripted row or `None`."""
        self.statements.append(statement)
        rows = self._next()
        return rows[0] if rows else None

    async def scalars(self, statement: ClauseElement) -> list[object]:
        """Record a statement and return the next scripted rows."""
        self.statements.append(statement)
        return list(self._next())
