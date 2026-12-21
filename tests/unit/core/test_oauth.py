"""OAuth for connectors: redirect rules, PKCE, code and token lifetimes, audience binding."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core import oauth
from twiggy.core.accounts import MAX_TOKEN_LABEL_CHARS, revoke_personal_token
from twiggy.core.oauth import (
    CLAUDE_CALLBACK,
    MAX_CONNECTOR_TOKENS_PER_USER,
    REGISTER_DAILY_PER_IP,
    REGISTER_RATE_PER_MINUTE,
    ConsentMismatch,
    OAuthError,
    allowed_redirect_uri,
    redirect_matches,
    s256,
)
from twiggy.core.tokens import mint_api_token, verify_bearer
from twiggy.core.users import create_eval_user
from twiggy.db.models import ApiToken, OAuthClient, OAuthCode, OAuthToken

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


async def _client(
    db: AsyncSession, clock: Clock, uri: str = CLAUDE_CALLBACK, **kw: int
) -> OAuthClient:
    return await oauth.register_client(
        db, name="Claude", redirect_uris=[uri], now=clock.now(), **kw
    )


async def _start(db: AsyncSession, clock: Clock, client: OAuthClient) -> oauth.Started:
    return await oauth.start_authorization(
        db,
        client=client,
        redirect_uri=CLAUDE_CALLBACK,
        code_challenge=CHALLENGE,
        state="s1",
        resource=RESOURCE,
        now=clock.now(),
    )


async def _code(db: AsyncSession, clock: Clock, client: OAuthClient, user_id: str) -> str:
    started = await _start(db, clock, client)
    redirect = await oauth.approve(db, started.handle, started.browser, user_id, clock.now())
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


async def _connect(db: AsyncSession, clock: Clock, client: OAuthClient, user_id: str) -> str:
    return await _exchange(db, clock, client, await _code(db, clock, client, user_id))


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
    started = await _start(db, clock, client)
    assert await oauth.pending_request(db, started.handle, started.browser, clock.now())
    clock.advance(600)
    assert await oauth.pending_request(db, started.handle, started.browser, clock.now()) is None
    assert (
        await oauth.approve(db, started.handle, started.browser, user.user_id, clock.now()) is None
    )


async def test_only_the_browser_that_started_a_request_can_answer_it(
    db: AsyncSession, clock: Clock
):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    started = await _start(db, clock, client)
    for browser in (None, "", "someone-elses-cookie"):
        with pytest.raises(ConsentMismatch):
            await oauth.pending_request(db, started.handle, browser, clock.now())
        with pytest.raises(ConsentMismatch):
            await oauth.approve(db, started.handle, browser, user.user_id, clock.now())
        with pytest.raises(ConsentMismatch):
            await oauth.deny(db, started.handle, browser, clock.now())
    # The refusals left the request alone; its own browser answers it, once.
    assert await oauth.approve(db, started.handle, started.browser, user.user_id, clock.now())
    assert (
        await oauth.approve(db, started.handle, started.browser, user.user_id, clock.now()) is None
    )
    row_count = await db.scalar(select(func.count()).select_from(oauth.OAuthRequest))
    assert row_count == 0


async def test_connector_tokens_work_only_for_their_resource(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    token = await _connect(db, clock, client, user.user_id)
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


async def test_reusing_a_code_revokes_the_token_it_issued(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    code = await _code(db, clock, client, user.user_id)
    token = await _exchange(db, clock, client, code)
    assert await verify_bearer(db, token, clock.now(), resource=RESOURCE) == user.user_id
    with pytest.raises(OAuthError) as e:
        await _exchange(db, clock, client, code)
    assert e.value.error == "invalid_grant"
    assert await verify_bearer(db, token, clock.now(), resource=RESOURCE) is None
    link = (await db.scalars(select(OAuthToken))).one()
    assert link.code_hash is not None and code not in repr(link.__dict__)


async def test_a_full_cap_recovers_by_evicting_the_oldest_unused_clients(
    db: AsyncSession, clock: Clock
):
    first = await _client(db, clock, max_clients=3)
    clock.advance(60)
    second = await _client(db, clock, max_clients=3)
    third = await _client(db, clock, max_clients=3)
    # All three are younger than 15 minutes: someone may be signing in with them.
    with pytest.raises(OAuthError) as e:
        await _client(db, clock, max_clients=3)
    assert e.value.status == 503
    clock.advance(15 * 60)
    fourth = await _client(db, clock, max_clients=3)
    ids = set(await db.scalars(select(OAuthClient.id)))
    assert ids == {second.id, third.id, fourth.id}  # only the oldest went
    assert first.id not in ids


async def test_a_client_with_a_live_token_holds_its_place_until_revoked(
    db: AsyncSession, clock: Clock
):
    user = await create_eval_user(db, {}, clock.now())
    used = await _client(db, clock, max_clients=1)
    await _connect(db, clock, used, user.user_id)
    clock.advance(24 * 60 * 60)
    with pytest.raises(OAuthError):
        await _client(db, clock, max_clients=1)
    assert set(await db.scalars(select(OAuthClient.id))) == {used.id}

    token_id = await db.scalar(select(OAuthToken.api_token_id))
    assert token_id is not None
    assert await revoke_personal_token(db, user.user_id, token_id, clock.now())
    newcomer = await _client(db, clock, max_clients=1)
    assert set(await db.scalars(select(OAuthClient.id))) == {newcomer.id}
    assert await db.scalar(select(func.count()).select_from(OAuthToken)) == 0


async def test_clients_whose_tokens_all_expired_are_pruned_after_a_day(
    db: AsyncSession, clock: Clock
):
    user = await create_eval_user(db, {}, clock.now())
    used = await _client(db, clock)
    await _connect(db, clock, used, user.user_id)
    clock.advance(29 * 24 * 60 * 60)
    await _client(db, clock)
    assert used.id in set(await db.scalars(select(OAuthClient.id)))  # token still live
    clock.advance(24 * 60 * 60)  # 30 days: the token has expired
    await _client(db, clock)
    assert used.id not in set(await db.scalars(select(OAuthClient.id)))


async def test_each_user_keeps_at_most_20_connector_tokens(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    tokens: list[str] = []
    for _ in range(MAX_CONNECTOR_TOKENS_PER_USER + 1):
        tokens.append(await _connect(db, clock, client, user.user_id))
        clock.advance(1)
    live = [t for t in tokens if await verify_bearer(db, t, clock.now(), resource=RESOURCE)]
    assert live == tokens[1:]  # the oldest was revoked to make room
    # Personal tokens made in Settings do not count, and are never revoked by this.
    personal = await mint_api_token(db, user.user_id, "personal", "cli", clock.now())
    await _connect(db, clock, client, user.user_id)
    assert await verify_bearer(db, personal, clock.now()) == user.user_id


async def test_registration_limits_per_ip_per_minute_and_per_day(db: AsyncSession, clock: Clock):
    for _ in range(REGISTER_RATE_PER_MINUTE):
        assert await oauth.registration_limited(db, "1.2.3.4", clock.now()) is None
    assert await oauth.registration_limited(db, "1.2.3.4", clock.now()) == 60
    assert await oauth.registration_limited(db, "5.6.7.8", clock.now()) is None  # its own count

    clock.advance(60)
    hits = REGISTER_RATE_PER_MINUTE + 1  # the refused one counts too
    while hits < REGISTER_DAILY_PER_IP:
        assert await oauth.registration_limited(db, "1.2.3.4", clock.now()) is None
        hits += 1
        if hits % REGISTER_RATE_PER_MINUTE == 0:
            clock.advance(60)
    clock.advance(60)
    # The day's allowance is spent: wait until midnight UTC.
    retry = await oauth.registration_limited(db, "1.2.3.4", clock.now())
    assert retry is not None
    midnight = clock.now().replace(hour=0, minute=0, second=0) + timedelta(days=1)
    assert retry == int((midnight - clock.now()).total_seconds())
    clock.advance(retry)
    assert await oauth.registration_limited(db, "1.2.3.4", clock.now()) is None


async def test_the_label_keeps_its_suffix(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await oauth.register_client(
        db, name="A" * 100, redirect_uris=[CLAUDE_CALLBACK], now=clock.now()
    )
    await _connect(db, clock, client, user.user_id)
    label = await db.scalar(
        select(ApiToken.label).join(OAuthToken, OAuthToken.api_token_id == ApiToken.id)
    )
    assert label is not None and label.endswith("… (connector)")
    assert len(label) == MAX_TOKEN_LABEL_CHARS


async def test_registration_refuses_bad_redirects(db: AsyncSession, clock: Clock):
    for uris in ([], ["https://evil.example/cb"], [CLAUDE_CALLBACK] * 6):
        with pytest.raises(OAuthError):
            await oauth.register_client(db, name="c", redirect_uris=uris, now=clock.now())


async def test_the_audience_lives_on_the_token_itself(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    token = await _connect(db, clock, client, user.user_id)
    row = (await db.scalars(select(ApiToken).where(ApiToken.audience.is_not(None)))).one()
    assert row.audience == RESOURCE
    # Losing the binding row, however it happens, never widens what the token can do.
    await db.execute(delete(OAuthToken))
    await db.flush()
    assert await verify_bearer(db, token, clock.now()) is None
    assert await verify_bearer(db, token, clock.now(), resource="https://x.example/mcp") is None
    assert await verify_bearer(db, token, clock.now(), resource=RESOURCE) == user.user_id


async def test_deleting_clients_never_removes_a_live_binding(db: AsyncSession, clock: Clock):
    """The race: a client chosen for pruning gets a token before the delete runs."""
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock)
    other = await _client(db, clock)
    token = await _connect(db, clock, client, user.user_id)
    await oauth._delete_clients(db, [client.id, other.id], clock.now())  # pyright: ignore[reportPrivateUsage]
    ids = set(await db.scalars(select(OAuthClient.id)))
    assert ids == {client.id}  # skipped, not failed: the other one still went
    assert (await db.scalars(select(OAuthToken))).one().client_id == client.id
    assert await verify_bearer(db, token, clock.now(), resource=RESOURCE) == user.user_id


async def test_deleting_clients_never_cascades_away_a_sign_in_that_just_started(
    db: AsyncSession, clock: Clock
):
    """The race: a client chosen for pruning gets a consent request, or a code, before the
    delete runs. The delete re-checks, so neither is cascaded away with the client."""
    user = await create_eval_user(db, {}, clock.now())
    asking = await _client(db, clock)
    coded = await _client(db, clock)
    idle = await _client(db, clock)
    started = await _start(db, clock, asking)
    await _code(db, clock, coded, user.user_id)
    await oauth._delete_clients(db, [asking.id, coded.id, idle.id], clock.now())  # pyright: ignore[reportPrivateUsage]
    assert set(await db.scalars(select(OAuthClient.id))) == {asking.id, coded.id}
    assert (await db.scalars(select(OAuthCode))).one().client_id == coded.id
    # The pending consent survived too: it can still be answered.
    redirect = await oauth.approve(db, started.handle, started.browser, user.user_id, clock.now())
    assert redirect is not None and "code=" in redirect


async def test_a_client_mid_sign_in_is_never_evicted_or_pruned(db: AsyncSession, clock: Clock):
    user = await create_eval_user(db, {}, clock.now())
    client = await _client(db, clock, max_clients=1)
    clock.advance(24 * 60 * 60)
    # A consent is pending: the client stays, through eviction and the day-old prune alike.
    started = await _start(db, clock, client)
    with pytest.raises(OAuthError):
        await _client(db, clock, max_clients=1)
    # Approved: now a code is waiting to be exchanged.
    assert await oauth.approve(db, started.handle, started.browser, user.user_id, clock.now())
    with pytest.raises(OAuthError):
        await _client(db, clock, max_clients=1)
    assert set(await db.scalars(select(OAuthClient.id))) == {client.id}
    clock.advance(60)  # the code has expired, unused
    newcomer = await _client(db, clock, max_clients=1)
    assert set(await db.scalars(select(OAuthClient.id))) == {newcomer.id}
