from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import partial
from typing import Final, override

import structlog
from dishka import AsyncContainer
from fastapi import Request
from graphql import GraphQLError
from strawberry.extensions import QueryDepthLimiter
from strawberry.fastapi import BaseContext, GraphQLRouter
from strawberry.schema import Schema
from strawberry.tools import merge_types
from strawberry.types import ExecutionContext, Info

from app.adapters.inbound.http.auth import Authenticator, Principal
from app.adapters.inbound.http.errors import INTERNAL, error_kind

BEARER_PREFIX: Final[str] = "bearer "
INTERNAL_MESSAGE: Final[str] = "Internal server error"

log = structlog.get_logger()


@dataclass
class Context(BaseContext):
    """What a resolver needs: the application container, the authenticator and the token."""

    container: AsyncContainer
    authenticator: Authenticator
    authorization: str | None

    def __post_init__(self) -> None:
        BaseContext.__init__(self)

    async def require(self, scope: str) -> Principal:
        """Authenticate the request's bearer token and require `scope`, as REST routes do."""
        return (await self.authenticator.authenticate(self.token)).require(scope)

    @property
    def token(self) -> str | None:
        """Return the bearer token of the `Authorization` header, if there is one."""
        header = self.authorization
        if header is None or not header.lower().startswith(BEARER_PREFIX):
            return None
        return header[len(BEARER_PREFIX) :].strip() or None

    def scope(self) -> AbstractAsyncContextManager[AsyncContainer]:
        """Open a request scope for one resolver; fields of a query may run concurrently."""
        return self.container()


GQLInfo = Info[Context, None]


async def context(request: Request) -> Context:
    """Build the context from the application container the lifespan stored."""
    container: AsyncContainer = request.app.state.dishka_container
    return Context(
        container,
        await container.get(Authenticator),
        request.headers.get("Authorization"),
    )


class SafeSchema(Schema):
    """Report errors with the `code` of the REST error table and hide unexpected failures."""

    @override
    def process_errors(
        self,
        errors: list[GraphQLError],
        execution_context: ExecutionContext | None = None,
    ) -> None:
        """Set `extensions.code` and replace the message of an unexpected failure."""
        for error in errors:
            extensions = error.extensions or {}
            error.extensions = extensions
            original = error.original_error
            if original is None or isinstance(original, GraphQLError):
                extensions.setdefault("code", "INVALID_INPUT")
                continue
            kind = error_kind(original)
            if kind == INTERNAL:
                log.error("graphql_failed", error=type(original).__name__)
                error.message = INTERNAL_MESSAGE
            else:
                error.message = str(original)
            extensions["code"] = kind[1]


def graphql_router(
    queries: list[type],
    mutations: list[type],
    *,
    max_depth: int,
    graphiql: bool,
) -> GraphQLRouter[Context, None]:
    """Merge the feature queries and mutations into one schema served by one router.

    Only `POST` runs operations: no queries over `GET`, no subscriptions. GraphiQL answers
    a browser's `GET` only when `graphiql` is set.
    """
    schema = SafeSchema(
        query=merge_types("Query", tuple(queries)),
        mutation=merge_types("Mutation", tuple(mutations)),
        extensions=[partial(QueryDepthLimiter, max_depth=max_depth)],
    )
    return GraphQLRouter(
        schema,
        context_getter=context,
        graphql_ide="graphiql" if graphiql else None,
        allow_queries_via_get=False,
        subscription_protocols=(),
    )
