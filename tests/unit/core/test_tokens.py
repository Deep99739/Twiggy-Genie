import hashlib
import hmac
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core.ratelimit import hit_rate_limit
from twiggy.core.tokens import mint_api_token, mint_internal_token, verify_bearer
from twiggy.core.users import create_eval_user
from twiggy.db.models import ApiToken, RateLimit


async def test_tokens(db: AsyncSession, clock: Clock, internal_secret: str):
    u = await create_eval_user(db, {}, clock.now())
    assert await verify_bearer(db, u.token, clock.now()) == u.user_id
    assert await verify_bearer(db, "twg_" + "x" * 43, clock.now()) is None
    assert await verify_bearer(db, u.token, clock.now() + timedelta(days=15)) is None  # 14-day life
    rows = (await db.execute(text("select * from api_tokens"))).all()
    assert u.token not in repr(rows)  # only the hash is stored
    twi = mint_internal_token(u.user_id, clock.now())
    assert await verify_bearer(db, twi, clock.now()) == u.user_id
    assert await verify_bearer(db, twi, clock.now() + timedelta(seconds=301)) is None
    assert await verify_bearer(db, twi[:-2] + "zz", clock.now()) is None
    assert await verify_bearer(db, "", clock.now()) is None


async def test_token_stored_as_sha256(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    row = (await db.scalars(select(ApiToken).where(ApiToken.user_id == u.user_id))).one()
    assert row.token_hash == hashlib.sha256(u.token.encode()).hexdigest()


async def test_eval_token_valid_until_expiry(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    almost = clock.now() + timedelta(days=14) - timedelta(seconds=1)
    assert await verify_bearer(db, u.token, almost) == u.user_id
    assert await verify_bearer(db, u.token, clock.now() + timedelta(days=14)) is None


async def test_verify_updates_last_used(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    later = clock.now() + timedelta(hours=2)
    assert await verify_bearer(db, u.token, later) == u.user_id
    row = (await db.scalars(select(ApiToken).where(ApiToken.user_id == u.user_id))).one()
    assert row.last_used_at == later


async def test_last_used_is_written_at_most_once_a_minute(db: AsyncSession, clock: Clock):
    """Each bearer request verifies the token; only a stale last_used_at is rewritten."""
    u = await create_eval_user(db, {}, clock.now())
    first = clock.now() + timedelta(hours=1)
    assert await verify_bearer(db, u.token, first) == u.user_id
    row = (await db.scalars(select(ApiToken).where(ApiToken.user_id == u.user_id))).one()
    assert row.last_used_at == first
    for seconds in (1, 30, 59):
        assert await verify_bearer(db, u.token, first + timedelta(seconds=seconds))
        assert not db.dirty and row.last_used_at == first
    later = first + timedelta(seconds=60)
    assert await verify_bearer(db, u.token, later) == u.user_id
    assert row.last_used_at == later


async def test_revoked_token_rejected(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    await db.execute(
        update(ApiToken).where(ApiToken.user_id == u.user_id).values(revoked_at=clock.now())
    )
    assert await verify_bearer(db, u.token, clock.now()) is None


async def test_personal_token(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    token = await mint_api_token(db, u.user_id, "personal", "laptop", clock.now())
    assert token.startswith("twg_") and token != u.token
    assert await verify_bearer(db, token, clock.now() + timedelta(days=400)) == u.user_id
    row = (
        await db.scalars(
            select(ApiToken).where(ApiToken.user_id == u.user_id, ApiToken.kind == "personal")
        )
    ).one()
    assert row.label == "laptop"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " ",
        "twg_",
        "twg_short",
        "Bearer twg_" + "a" * 43,
        "twg_" + "a" * 44,
        "twg_" + "é" * 43,
        "twg_" + "\ud800" * 43,
        "twi_",
        "twi_usr_x",
        "twi_usr_x.123",
        "twi_usr_x.notanumber.abc",
        "twi_usr_x.123.abc.def",
        "twi_." + "1" * 10 + "." + "0" * 64,
        "twi_usr_é.9999999999." + "0" * 64,
        "twi_usr_x.٩٩٩٩٩٩٩٩٩٩." + "0" * 64,
        "xyz",
        "\x00",
    ],
)
async def test_malformed_tokens_rejected(
    db: AsyncSession, clock: Clock, internal_secret: str, bad: str
):
    assert await verify_bearer(db, bad, clock.now()) is None


async def test_internal_token_shape_and_tampering(
    db: AsyncSession, clock: Clock, internal_secret: str
):
    u = await create_eval_user(db, {}, clock.now())
    twi = mint_internal_token(u.user_id, clock.now(), ttl_seconds=60)
    user_id, expiry, mac = twi.removeprefix("twi_").split(".")
    assert user_id == u.user_id
    assert int(expiry) == int(clock.now().timestamp()) + 60
    assert len(mac) == 64
    # Same signature, someone else's id or a later expiry: rejected.
    assert await verify_bearer(db, f"twi_usr_{'0' * 24}.{expiry}.{mac}", clock.now()) is None
    assert await verify_bearer(db, f"twi_{user_id}.{int(expiry) + 999}.{mac}", clock.now()) is None
    assert await verify_bearer(db, twi, clock.now() + timedelta(seconds=59)) == u.user_id
    assert await verify_bearer(db, twi, clock.now() + timedelta(seconds=60)) is None


async def test_internal_token_fails_closed_without_secret(
    db: AsyncSession, clock: Clock, internal_secret: str, monkeypatch: pytest.MonkeyPatch
):
    from twiggy.config import get_settings

    u = await create_eval_user(db, {}, clock.now())
    twi = mint_internal_token(u.user_id, clock.now())
    assert await verify_bearer(db, twi, clock.now()) == u.user_id
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", "")
    get_settings.cache_clear()
    assert await verify_bearer(db, twi, clock.now()) is None
    with pytest.raises(RuntimeError):
        mint_internal_token(u.user_id, clock.now())


async def test_internal_token_signed_with_other_secret_rejected(
    db: AsyncSession, clock: Clock, internal_secret: str, monkeypatch: pytest.MonkeyPatch
):
    from twiggy.config import get_settings

    u = await create_eval_user(db, {}, clock.now())
    twi = mint_internal_token(u.user_id, clock.now())
    assert await verify_bearer(db, twi, clock.now()) == u.user_id
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", "a-different-secret")
    get_settings.cache_clear()
    assert await verify_bearer(db, twi, clock.now()) is None


async def test_internal_token_for_an_unknown_user_is_rejected(
    db: AsyncSession, clock: Clock, internal_secret: str
):
    """A correctly signed token still needs a real user behind it."""
    ghost = mint_internal_token("usr_" + "a" * 24, clock.now())
    assert await verify_bearer(db, ghost, clock.now()) is None
    u = await create_eval_user(db, {}, clock.now())
    assert await verify_bearer(db, mint_internal_token(u.user_id, clock.now()), clock.now()) == (
        u.user_id
    )


async def test_rate_limit(db: AsyncSession, clock: Clock):
    for _ in range(3):
        assert await hit_rate_limit(db, "k", 3, clock.now()) is False
    assert await hit_rate_limit(db, "k", 3, clock.now()) is True
    assert await hit_rate_limit(db, "other", 3, clock.now()) is False
    # Same minute, later second: same window.
    assert await hit_rate_limit(db, "k", 3, clock.now() + timedelta(seconds=59)) is True
    # Next minute: a fresh window.
    assert await hit_rate_limit(db, "k", 3, clock.now() + timedelta(seconds=60)) is False
    rows = (await db.scalars(select(RateLimit).where(RateLimit.key == "k"))).all()
    assert sorted(r.count for r in rows) == [1, 5]
    assert {r.window_start.second for r in rows} == {0}


async def test_internal_token_signature_is_domain_separated(
    db: AsyncSession, clock: Clock, internal_secret: str
):
    """An HMAC of the bare message under the same secret (e.g. from another use) is refused."""
    user_id = (await create_eval_user(db, {}, clock.now())).user_id
    expiry = int(clock.now().timestamp()) + 300
    bare = hmac.new(internal_secret.encode(), f"{user_id}.{expiry}".encode(), hashlib.sha256)
    forged = f"twi_{user_id}.{expiry}.{bare.hexdigest()}"
    assert await verify_bearer(db, forged, clock.now()) is None
    assert forged != mint_internal_token(user_id, clock.now())
    assert await verify_bearer(db, mint_internal_token(user_id, clock.now()), clock.now()) == (
        user_id
    )


async def test_an_eval_token_refuses_a_ttl_of_its_own(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    with pytest.raises(ValueError):
        await mint_api_token(db, u.user_id, "eval", "x", clock.now(), ttl=timedelta(days=1))
    personal = await mint_api_token(
        db, u.user_id, "personal", "x", clock.now(), ttl=timedelta(days=1)
    )
    assert await verify_bearer(db, personal, clock.now() + timedelta(hours=23)) == u.user_id
    assert await verify_bearer(db, personal, clock.now() + timedelta(days=1)) is None
