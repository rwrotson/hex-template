import json
from base64 import urlsafe_b64encode

import pytest

from app.adapters.inbound.http.auth import UnauthenticatedError
from app.adapters.inbound.http.jwt_verifier import JWTVerifier
from app.application.errors import DependencyUnavailableError
from tests.adapters.inbound.http.jwks import (
    AUDIENCE,
    ISSUER,
    JWKS_URL,
    FakeIssuer,
    jwk,
    token,
)


class Clock:
    """A controllable monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_verifier(issuer: FakeIssuer, clock: Clock | None = None) -> JWTVerifier:
    return JWTVerifier(
        issuer.client(),
        issuer=ISSUER,
        audience=AUDIENCE,
        jwks_url=JWKS_URL,
        max_age=300,
        unknown_key_interval=2,
        clock=clock or Clock(),
    )


async def test_valid_token_yields_subject_and_scopes() -> None:
    issuer = FakeIssuer()

    principal = await make_verifier(issuer).authenticate(token(scope="todos:read jobs:manage"))

    assert principal.subject == "service-account"
    assert principal.scopes == {"todos:read", "jobs:manage"}
    assert not principal.unrestricted


async def test_missing_scope_claim_means_no_scopes() -> None:
    principal = await make_verifier(FakeIssuer()).authenticate(token(scope=None))

    assert principal.scopes == frozenset()


async def test_audience_may_be_a_list() -> None:
    principal = await make_verifier(FakeIssuer()).authenticate(token(aud=["other", AUDIENCE]))

    assert principal.subject == "service-account"


@pytest.mark.parametrize("value", [None, ""])
async def test_missing_token_is_unauthenticated(value: str | None) -> None:
    issuer = FakeIssuer()

    with pytest.raises(UnauthenticatedError, match="bearer token is required"):
        await make_verifier(issuer).authenticate(value)

    assert issuer.requests == 0


def forged_header(header: dict[str, object]) -> str:
    segment = urlsafe_b64encode(json.dumps(header).encode()).rstrip(b"=").decode()
    return f"{segment}.e30.c2ln"


@pytest.mark.parametrize(
    "value",
    [
        "not-a-jwt",
        token(algorithm="HS256"),
        token(algorithm="none"),
        token(kid=None),
        forged_header({"alg": "RS256", "kid": 7}),
        token(iss="https://evil.example.com"),
        token(aud="other-api"),
        token(exp=1),
        token(exp=None),
        token(sub=None),
        token(sub=""),
        token(iss=None),
        token(aud=None),
        token(scope=["todos:read"]),
        token(seed=1),
    ],
    ids=[
        "garbage",
        "hs256",
        "none",
        "no-kid",
        "non-string-kid",
        "issuer",
        "audience",
        "expired",
        "no-exp",
        "no-sub",
        "empty-sub",
        "no-iss",
        "no-aud",
        "scope-not-string",
        "wrong-signature",
    ],
)
async def test_invalid_tokens_are_rejected(value: str) -> None:
    with pytest.raises(UnauthenticatedError):
        await make_verifier(FakeIssuer()).authenticate(value)


async def test_unknown_kid_refreshes_at_most_once_per_interval() -> None:
    issuer = FakeIssuer()
    clock = Clock()
    verifier = make_verifier(issuer, clock)
    await verifier.authenticate(token())

    with pytest.raises(UnauthenticatedError):
        await verifier.authenticate(token(kid="rotated", seed=1))
    assert issuer.requests == 1
    clock.now += 3
    with pytest.raises(UnauthenticatedError):
        await verifier.authenticate(token(kid="rotated", seed=1))

    assert issuer.requests == 2


async def test_rotated_key_is_picked_up_after_the_interval() -> None:
    issuer = FakeIssuer()
    clock = Clock()
    verifier = make_verifier(issuer, clock)
    await verifier.authenticate(token())
    issuer.keys = [jwk(), jwk("rotated", seed=1)]
    clock.now += 3

    principal = await verifier.authenticate(token(kid="rotated", seed=1))

    assert principal.subject == "service-account"
    assert issuer.requests == 2


async def test_keys_are_cached_until_the_maximum_age() -> None:
    issuer = FakeIssuer()
    clock = Clock()
    verifier = make_verifier(issuer, clock)

    await verifier.authenticate(token())
    clock.now += 299
    await verifier.authenticate(token())
    assert issuer.requests == 1
    clock.now += 2
    await verifier.authenticate(token())

    assert issuer.requests == 2


async def test_outage_is_unavailable_not_unauthenticated() -> None:
    issuer = FakeIssuer()
    issuer.unreachable = True

    with pytest.raises(DependencyUnavailableError):
        await make_verifier(issuer).authenticate(token())


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, None),
        (200, "not an object"),
        (200, {"keys": []}),
        (200, {"keys": [{"kty": "oct", "k": "AAAA", "kid": "key-1"}]}),
        (200, {"keys": [{**jwk(), "kid": None}]}),
        (200, {"nothing": 1}),
    ],
)
async def test_unusable_jwks_is_unavailable(status: int, body: object) -> None:
    issuer = FakeIssuer()
    issuer.status = status
    issuer.body = body

    with pytest.raises(DependencyUnavailableError):
        await make_verifier(issuer).authenticate(token())


async def test_failed_refresh_keeps_cached_keys() -> None:
    issuer = FakeIssuer()
    clock = Clock()
    verifier = make_verifier(issuer, clock)
    await verifier.authenticate(token())
    issuer.unreachable = True

    with pytest.raises(DependencyUnavailableError):
        await verifier.refresh(force=True)

    assert (await verifier.authenticate(token())).subject == "service-account"


async def test_forced_refresh_ignores_fresh_cache() -> None:
    issuer = FakeIssuer()
    verifier = make_verifier(issuer)

    await verifier.refresh()
    await verifier.refresh()
    await verifier.refresh(force=True)

    assert issuer.requests == 2
