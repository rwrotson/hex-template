from collections.abc import AsyncIterator

from dishka import Provider, Scope, provide
from httpx2 import AsyncClient

from app.adapters.inbound.http.auth import Authenticator
from app.adapters.inbound.http.jwt_verifier import JWTVerifier
from app.bootstrap.readiness import DependencyCheck
from app.config import AuthSettings, Settings


def jwt_settings(settings: Settings) -> tuple[AuthSettings, str, str, str]:
    """Return the auth section and its issuer, audience and JWKS URL, which JWT mode requires."""
    auth = settings.auth
    if auth.issuer is None or auth.audience is None or auth.jwks_url is None:
        raise RuntimeError("JWTProvider requires APP_AUTH__ISSUER, __JWKS_URL and __AUDIENCE")
    return auth, auth.issuer, auth.audience, auth.jwks_url


class JWTProvider(Provider):
    """JWKS HTTP client, JWT authenticator and readiness check; replaces the fail-closed default."""

    @provide(scope=Scope.APP)
    async def client(self, settings: Settings) -> AsyncIterator[AsyncClient]:
        """Create the JWKS client; no request is sent until the first token or readiness check."""
        client = AsyncClient(timeout=settings.auth.jwks_timeout)
        yield client
        await client.aclose()

    @provide(scope=Scope.APP)
    def verifier(self, client: AsyncClient, settings: Settings) -> JWTVerifier:
        """Verify tokens against the issuer's JWKS."""
        auth, issuer, audience, jwks_url = jwt_settings(settings)
        return JWTVerifier(
            client,
            issuer=issuer,
            audience=audience,
            jwks_url=jwks_url,
            max_age=auth.jwks_max_age,
            unknown_key_interval=auth.jwks_unknown_key_interval,
        )

    @provide(scope=Scope.APP)
    def authenticator(self, verifier: JWTVerifier) -> Authenticator:
        """Authenticate requests with the JWT verifier."""
        return verifier

    @provide(scope=Scope.APP)
    def auth_check(self, verifier: JWTVerifier) -> DependencyCheck:
        """Fetch the JWKS; a failure keeps the cached keys."""

        async def probe() -> None:
            await verifier.refresh(force=True)

        return DependencyCheck("auth", probe)
