from dataclasses import dataclass
from typing import Annotated, Final, Protocol, Self, final, override

from dishka.integrations.fastapi import FromDishka, inject
from fastapi import Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

LOCAL_SUBJECT: Final[str] = "local"


class UnauthenticatedError(Exception):
    """Reject a request without valid credentials."""


class ForbiddenError(Exception):
    """Reject an authenticated request that lacks a required scope."""


@final
@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated subject and the scopes it was granted."""

    subject: str
    scopes: frozenset[str]
    unrestricted: bool = False

    def require(self, scope: str) -> Self:
        """Return the principal if it holds `scope`, otherwise raise `ForbiddenError`."""
        if not self.unrestricted and scope not in self.scopes:
            raise ForbiddenError(f"Scope {scope} is required")
        return self


class Authenticator(Protocol):
    """Turn a bearer token into a principal."""

    async def authenticate(self, token: str | None) -> Principal:
        """Return the principal.

        Raise `UnauthenticatedError` for a missing or invalid token and
        `DependencyUnavailableError` when the identity provider cannot be reached.
        """
        ...


@final
class RejectingAuthenticator(Authenticator):
    """Fail closed while no identity provider is configured."""

    @override
    async def authenticate(self, token: str | None) -> Principal:
        """Reject every request."""
        raise UnauthenticatedError("Authentication is not configured")


@final
class LocalAuthenticator(Authenticator):
    """Grant every request a local principal with every scope; for development only."""

    @override
    async def authenticate(self, token: str | None) -> Principal:
        """Return the local principal regardless of the token."""
        return Principal(LOCAL_SUBJECT, frozenset(), unrestricted=True)


bearer = HTTPBearer(auto_error=False)


@inject
async def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    authenticator: FromDishka[Authenticator],
) -> Principal:
    """Authenticate the request's bearer token."""
    return await authenticator.authenticate(
        None if credentials is None else credentials.credentials
    )


CurrentPrincipal = Annotated[Principal, Security(current_principal)]
