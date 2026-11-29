import asyncio
from collections.abc import Callable
from time import monotonic
from typing import Any, Final, final, override

import jwt
from httpx2 import AsyncClient, HTTPError

from app.adapters.inbound.http.auth import Authenticator, Principal, UnauthenticatedError
from app.application.errors import DependencyUnavailableError

ALGORITHM: Final[str] = "RS256"
REQUIRED_CLAIMS: Final[list[str]] = ["iss", "aud", "sub", "exp"]
INVALID: Final[str] = "Invalid token"
# Everything a missing, malformed or unusable JWKS response can raise.
JWKS_ERRORS: Final = (HTTPError, ValueError, TypeError, KeyError, AttributeError, jwt.PyJWTError)


@final
class JWTVerifier(Authenticator):
    """Verify RS256 bearer tokens against the issuer's cached JWKS.

    The key set is fetched on first use, refreshed after `max_age` seconds and, at most every
    `unknown_key_interval` seconds, when a token names an unknown `kid`. A failed fetch raises
    `DependencyUnavailableError`; a token that fails verification raises `UnauthenticatedError`.
    """

    def __init__(  # noqa: PLR0913 - one keyword per verification rule
        self,
        client: AsyncClient,
        *,
        issuer: str,
        audience: str,
        jwks_url: str,
        max_age: float,
        unknown_key_interval: float,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._client = client
        self._issuer = issuer
        self._audience = audience
        self._jwks_url = jwks_url
        self._max_age = max_age
        self._unknown_key_interval = unknown_key_interval
        self._clock = clock
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()

    async def refresh(self, kid: str | None = None, *, force: bool = False) -> None:
        """Fetch the JWKS unless the cached keys are recent enough for `kid`.

        A failed fetch keeps the cached keys; `force` fetches even when they are fresh.
        """
        async with self._lock:
            known = kid is None or kid in self._keys
            interval = self._max_age if known else self._unknown_key_interval
            if not force and self._keys and self._clock() - self._fetched_at < interval:
                return
            try:
                response = await self._client.get(self._jwks_url)
                response.raise_for_status()
                data: Any = response.json()
                keys = {
                    key.key_id: key
                    for key in jwt.PyJWKSet.from_dict(data).keys
                    if key.key_id and key.algorithm_name == ALGORITHM
                }
                if not keys:
                    raise ValueError(f"The JWKS holds no {ALGORITHM} key with a kid")
            except JWKS_ERRORS as error:
                raise DependencyUnavailableError("The token verifier is unavailable") from error
            self._keys = keys
            self._fetched_at = self._clock()

    def _claims(self, token: str, key: jwt.PyJWK) -> dict[str, Any]:
        try:
            return jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                audience=self._audience,
                options={"require": REQUIRED_CLAIMS},
            )
        except jwt.PyJWTError as error:
            raise UnauthenticatedError(INVALID) from error

    @override
    async def authenticate(self, token: str | None) -> Principal:
        """Verify the token's signature and claims and return its subject and scopes."""
        if not token:
            raise UnauthenticatedError("A bearer token is required")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as error:
            raise UnauthenticatedError(INVALID) from error
        kid = header.get("kid")
        if header.get("alg") != ALGORITHM or not isinstance(kid, str):
            raise UnauthenticatedError(INVALID)
        await self.refresh(kid)
        key = self._keys.get(kid)
        if key is None:
            raise UnauthenticatedError(INVALID)
        claims = self._claims(token, key)
        scope = claims.get("scope", "")
        subject = claims["sub"]
        if not isinstance(scope, str) or not isinstance(subject, str) or not subject:
            raise UnauthenticatedError(INVALID)
        return Principal(subject, frozenset(scope.split()))
