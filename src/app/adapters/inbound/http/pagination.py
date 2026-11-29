from collections.abc import Sequence
from typing import Annotated, Final

from fastapi import Query
from pydantic import BaseModel

MAX_LIMIT: Final[int] = 100
DEFAULT_LIMIT: Final[int] = 20

Offset = Annotated[int, Query(ge=0, description="Number of items to skip")]
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Maximum number of items")]


class Page[T](BaseModel):
    """One page of a list; `has_more` reports whether a further page exists."""

    items: list[T]
    offset: int
    limit: int
    has_more: bool


def paginate[T](items: Sequence[T], offset: int, limit: int) -> Page[T]:
    """Build a page from up to `limit + 1` items; the extra item signals another page."""
    return Page(items=list(items[:limit]), offset=offset, limit=limit, has_more=len(items) > limit)
