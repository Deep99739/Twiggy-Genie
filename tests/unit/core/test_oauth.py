"""OAuth for connectors: redirect rules, PKCE, code and token lifetimes, audience binding."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core import oauth
from twiggy.core.oauth import (
    CLAUDE_CALLBACK,
    OAuthError,
    allowed_redirect_uri,
    redirect_matches,
    s256,
)
from twiggy.core.tokens import verify_bearer
from twiggy.core.users import create_eval_user
from twiggy.db.models import OAuthClient, OAuthCode

RESOURCE = "https://twiggy.example/mcp"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # RFC 7636 appendix B
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_s256_matches_rfc_7636():
    assert s256(VERIFIER) == CHALLENGE


@pytest.mark.parametrize(
    ("uri", "ok"),
    [
        (CLAUDE_CALLBACK, True),
        ("http://127.0.0.1/callback", True),
        ("http://127.0.0.1:53682/callback", True),
        ("http://localhost:3118/callback", True),
        ("http://localhost", True),
        ("http://[::1]:8080/cb", False),  # not one the brief allows
        ("https://claude.ai/api/mcp/auth_callback/", False),
        ("https://claude.ai:443/api/mcp/auth_callback", False),
        ("https://CLAUDE.ai/api/mcp/auth_callback", False),
        ("https://claude.ai/api/mcp/auth_callback#x", False),
        ("https://localhost/callback", False),
        ("http://localhost.evil.example/cb", False),
        ("http://127.0.0.1.evil.example/cb", False),
        ("http://user@127.0.0.1/cb", False),
        ("http://127.0.0.1:99999/cb", False),
        ("http://127.0.0.1/cb#frag", False),
        ("http://127.0.0.1/cb\nx", False),
        ("ftp://127.0.0.1/cb", False),
        ("", False),
    ],
)
def test_only_claude_and_loopback_may_be_registered(uri: str, ok: bool):
    assert allowed_redirect_uri(uri) is ok


def test_redirects_match_exactly_except_a_loopback_port():
    assert redirect_matches([CLAUDE_CALLBACK], CLAUDE_CALLBACK)
    assert not redirect_matches([CLAUDE_CALLBACK], CLAUDE_CALLBACK + "/")
    assert not redirect_matches([CLAUDE_CALLBACK], CLAUDE_CALLBACK + "?a=1")
    loop = ["http://127.0.0.1/callback"]
    assert redirect_matches(loop, "http://127.0.0.1/callback")
    assert redirect_matches(loop, "http://127.0.0.1:61000/callback")
    assert not redirect_matches(loop, "http://127.0.0.1:61000/callback/")
    assert not redirect_matches(loop, "http://127.0.0.1:61000/other")
    assert not redirect_matches(loop, "http://localhost:61000/callback")
    assert redirect_matches(["http://localhost:3118/callback"], "http://localhost:4000/callback")
    assert not redirect_matches(loop, "https://claude.ai/api/mcp/auth_callback")


async def _client(db: AsyncSession, clock: Clock, uri: str = CLAUDE_CALLBACK) -> OAuthClient:
    return await oauth.register_client(db, name="Claude", redirect_uris=[uri], now=clock.now())


async def _code(db: AsyncSession, clock: Clock, client: OAuthClient, user_id: str) -> str:
    handle = await oauth.start_authorization(
        db,
        client=client,
        redirect_uri=CLAUDE_CALLBACK,
        code_challenge=CHALLENGE,
        state="s1",
        resource=RESOURCE,
        now=clock.now(),
    )
    redirect = await oauth.approve(db, handle, user_id, clock.now())
    assert redirect is not None and "state=s1" in redirect
    return redirect.split("code=", 1)[1].split("&", 1)[0]


async def _exchange(db: AsyncSession, clock: Clock, client: OAuthClient, code: str) -> str:
    issued = await oauth.exchange_code(
        db,
        code=code,
        client_id=client.id,
        redirect_uri=CLAUDE_CALLBACK,
        code_verifier=VERIFIER,
        resource=None,
        now=clock.now(),
    )
    return issued.access_token


async def test_a_code_lives_exactly_60_seconds(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    code = await _code(db, clock, client, user.user_id)
    clock.advance(59)
    assert (await _exchange(db, clock, client, code)).startswith("twg_")

    late = await _code(db, clock, client, user.user_id)
    clock.advance(60)
    with pytest.raises(OAuthError) as e:
        await _exchange(db, clock, client, late)
    assert e.value.error == "invalid_grant"
    # Gone either way: a code is consumed by its first use, good or bad.
    assert await db.scalar(select(func.count()).select_from(OAuthCode)) == 0


async def test_a_consent_request_waits_ten_minutes(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    handle = await oauth.start_authorization(
        db,
        client=client,
        redirect_uri=CLAUDE_CALLBACK,
        code_challenge=CHALLENGE,
        state=None,
        resource=RESOURCE,
        now=clock.now(),
    )
    assert await oauth.pending_request(db, handle, clock.now()) is not None
    clock.advance(600)
    assert await oauth.pending_request(db, handle, clock.now()) is None
    assert await oauth.approve(db, handle, user.user_id, clock.now()) is None


async def test_connector_tokens_work_only_for_their_resource(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    token = await _exchange(db, clock, client, await _code(db, clock, client, user.user_id))
    assert await verify_bearer(db, token, clock.now(), resource=RESOURCE) == user.user_id
    assert await verify_bearer(db, token, clock.now()) is None  # e.g. the REST API
    assert await verify_bearer(db, token, clock.now(), resource="https://x.example/mcp") is None
    # Other tokens are untouched by the resource check.
    assert await verify_bearer(db, user.token, clock.now(), resource=RESOURCE) == user.user_id
    assert await verify_bearer(db, user.token, clock.now()) == user.user_id
    # Thirty days, then gone.
    later = clock.now() + timedelta(days=30)
    assert await verify_bearer(db, token, later - timedelta(seconds=1), resource=RESOURCE)
    assert await verify_bearer(db, token, later, resource=RESOURCE) is None


async def test_registration_is_capped_after_pruning_unused_clients(db: AsyncSession, clock: Clock):
    for _ in range(3):
        await oauth.register_client(
            db, name="c", redirect_uris=[CLAUDE_CALLBACK], now=clock.now(), max_clients=3
        )
    with pytest.raises(OAuthError) as e:
        await oauth.register_client(
            db, name="c", redirect_uris=[CLAUDE_CALLBACK], now=clock.now(), max_clients=3
        )
    assert e.value.status == 503
    # A day on, clients that never got a token make room; a client in use never does.
    user = await create_eval_user(db, {}, clock.now())
    used = (await db.scalars(select(OAuthClient).limit(1))).one()
    await _exchange(db, clock, used, await _code(db, clock, used, user.user_id))
    clock.advance(24 * 60 * 60)
    await oauth.register_client(
        db, name="c", redirect_uris=[CLAUDE_CALLBACK], now=clock.now(), max_clients=3
    )
    ids = set(await db.scalars(select(OAuthClient.id)))
    assert used.id in ids and len(ids) == 2


async def test_registration_refuses_bad_redirects(db: AsyncSession, clock: Clock):
    for uris in ([], ["https://evil.example/cb"], [CLAUDE_CALLBACK] * 6):
        with pytest.raises(OAuthError):
            await oauth.register_client(db, name="c", redirect_uris=uris, now=clock.now())
