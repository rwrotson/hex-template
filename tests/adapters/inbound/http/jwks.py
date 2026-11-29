import time
from collections.abc import Mapping
from functools import cache
from typing import Any, Final

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from dishka import Provider, Scope, provide
from httpx2 import AsyncClient, ConnectError, MockTransport, Request, Response

from app.config import AuthSettings

ISSUER: Final[str] = "https://idp.example.com/realms/test"
AUDIENCE: Final[str] = "hex-api"
JWKS_URL: Final[str] = "http://idp:8080/realms/test/protocol/openid-connect/certs"
KID: Final[str] = "key-1"


@cache
def private_key(seed: int = 0) -> rsa.RSAPrivateKey:
    """Generate one RSA key per `seed` for the whole test process."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(kid: str = KID, seed: int = 0, alg: str = "RS256") -> dict[str, Any]:
    """Return the public JWK of a test key."""
    public = jwt.algorithms.RSAAlgorithm.to_jwk(private_key(seed).public_key(), as_dict=True)
    return {**public, "kid": kid, "alg": alg, "use": "sig"}


def auth_settings() -> AuthSettings:
    """Return settings that enable JWT verification against the fake issuer."""
    return AuthSettings(issuer=ISSUER, jwks_url=JWKS_URL, audience=AUDIENCE)


def claims(**overrides: object) -> dict[str, object]:
    """Return valid claims for a read-only caller; `None` removes a claim."""
    base: dict[str, object] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "service-account",
        "exp": int(time.time()) + 300,
        "scope": "todos:read",
    }
    merged = {**base, **overrides}
    return {name: value for name, value in merged.items() if value is not None}


def token(
    kid: str | None = KID,
    seed: int = 0,
    algorithm: str = "RS256",
    **overrides: object,
) -> str:
    """Sign a token; `kid=None` omits the header and `algorithm="none"` leaves it unsigned."""
    headers = {} if kid is None else {"kid": kid}
    if algorithm == "HS256":
        return jwt.encode(claims(**overrides), "x" * 32, algorithm=algorithm, headers=headers)
    if algorithm == "none":
        return jwt.encode(claims(**overrides), "", algorithm="none", headers=headers)
    return jwt.encode(claims(**overrides), private_key(seed), algorithm=algorithm, headers=headers)


def bearer(**kwargs: Any) -> Mapping[str, str]:  # noqa: ANN401 - forwarded to token()
    """Return an Authorization header carrying a signed token."""
    return {"Authorization": f"Bearer {token(**kwargs)}"}


class FakeIssuer:
    """Serve a JWKS through an httpx mock transport and count the requests."""

    def __init__(self, keys: list[dict[str, Any]] | None = None) -> None:
        self.keys = [jwk()] if keys is None else keys
        self.requests = 0
        self.status = 200
        self.body: object = None
        self.unreachable = False

    def handle(self, request: Request) -> Response:
        """Answer one JWKS request according to the configured behavior."""
        self.requests += 1
        if self.unreachable:
            raise ConnectError("issuer is down")
        body = {"keys": self.keys} if self.body is None else self.body
        return Response(self.status, json=body)

    def client(self) -> AsyncClient:
        """Create a client whose transport is this issuer."""
        return AsyncClient(transport=MockTransport(self.handle))

    def provider(self) -> Provider:
        """Provide the client in place of the real one."""
        issuer = self

        class FakeIssuerProvider(Provider):
            @provide(scope=Scope.APP)
            def client(self) -> AsyncClient:
                return issuer.client()

        return FakeIssuerProvider()
