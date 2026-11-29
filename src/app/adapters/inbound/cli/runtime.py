import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import structlog
import typer
from dishka import AsyncContainer
from pydantic import TypeAdapter

from app.application.errors import ConflictError, DependencyUnavailableError, NotFoundError
from app.domain.errors import InvalidInputError, InvalidStateError

# Exit codes: 1 request rejected, 3 dependency unavailable, 70 internal error.
REJECTED: Final[int] = 1
UNAVAILABLE: Final[int] = 3
INTERNAL: Final[int] = 70

# The codes of the HTTP error table; subclasses inherit the code of their nearest mapped base.
ERRORS: Final[Mapping[type[Exception], str]] = {
    InvalidInputError: "INVALID_INPUT",
    NotFoundError: "NOT_FOUND",
    ConflictError: "CONFLICT",
    InvalidStateError: "INVALID_STATE",
    DependencyUnavailableError: "UNAVAILABLE",
}

type ContainerFactory = Callable[[], AsyncContainer]

log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class Page[T]:
    """One page of a list; `has_more` reports whether a further page exists."""

    items: list[T]
    offset: int
    limit: int
    has_more: bool


def paginate[T](items: Sequence[T], offset: int, limit: int) -> Page[T]:
    """Build a page from up to `limit + 1` items; the extra item signals another page."""
    return Page(list(items[:limit]), offset, limit, len(items) > limit)


def classify(error: Exception) -> tuple[str, str, int]:
    """Return the code, message and exit code of a failure.

    A refused or timed-out connection (`OSError`) means a dependency is down, not the CLI.
    """
    for cls in type(error).__mro__:
        if cls in ERRORS:
            code = ERRORS[cls]
            return code, str(error), UNAVAILABLE if code == "UNAVAILABLE" else REJECTED
    if isinstance(error, OSError):
        return "UNAVAILABLE", "Service unavailable", UNAVAILABLE
    return "INTERNAL", "Internal error", INTERNAL


async def call_use_case[U, R](
    factory: ContainerFactory,
    use_case: type[U],
    call: Callable[[U], Awaitable[R]],
) -> R:
    """Run `call` with a use case from a request scope of a fresh container."""
    container = factory()
    try:
        async with container() as request:
            return await call(await request.get(use_case))
    finally:
        await container.close()


def invoke[U, R](
    ctx: typer.Context,
    use_case: type[U],
    call: Callable[[U], Awaitable[R]],
) -> R:
    """Run a use case with the container factory of the root command.

    Any failure is printed as `CODE: message` on stderr and ends the command with its exit code.
    """
    try:
        return asyncio.run(call_use_case(ctx.obj, use_case, call))
    except Exception as error:  # noqa: BLE001 - the CLI boundary maps every error to an exit code
        code, message, status = classify(error)
        if status == INTERNAL:
            log.error("cli_failed", error=type(error).__name__)
        typer.echo(f"{code}: {message}", err=True)
        raise typer.Exit(status) from None


def emit(value: object) -> None:
    """Print a value as indented JSON."""
    typer.echo(TypeAdapter(type(value)).dump_json(value, indent=2).decode())
