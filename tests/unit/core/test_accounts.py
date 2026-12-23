"""Web accounts: sign-up, login sessions, onboarding, addresses and personal tokens."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core.accounts import (
    ADDRESS_MAX_KM_FROM_CENTROID,
    account_info,
    add_web_address,
    list_personal_tokens,
    log_in,
    log_out,
    mint_personal_token,
    revoke_personal_token,
    session_user,
    sign_up,
    update_web_address,
    update_web_profile,
)
from twiggy.core.cart import add_to_cart
from twiggy.core.constants import CITY_CENTROIDS, SESSION_TTL_DAYS
from twiggy.core.errors import DomainError
from twiggy.core.orders import place_order
from twiggy.core.quotes import preview_order
from twiggy.core.tokens import hash_token, verify_bearer
from twiggy.core.types import Ctx
from twiggy.core.users import create_eval_user, get_profile, list_addresses
from twiggy.db.models import Address, ApiToken, Quote, Session, User
from twiggy.db.models import Profile as ProfileRow

PASSWORD = "correct horse"


async def _sign_up(db: AsyncSession, clock: Clock, email: str = "asha@example.in") -> str:
    return await sign_up(db, email=email, password=PASSWORD, name="Asha", now=clock.now())


# --- sign-up and login --------------------------------------------------------------------------


async def test_sign_up_and_log_in(db: AsyncSession, clock: Clock):
    uid = await sign_up(
        db, email="Asha@Example.in", password=PASSWORD, name="Asha", now=clock.now()
    )
    token = await log_in(db, email="asha@example.in", password=PASSWORD, now=clock.now())
    assert token is not None
    assert await session_user(db, token, clock.now()) == uid
    assert await log_in(db, email="asha@example.in", password="wrong", now=clock.now()) is None
    assert await session_user(db, token, clock.now() + timedelta(days=31)) is None
    row = (await db.execute(text("select password_hash from users"))).scalar_one()
    assert row.startswith("$argon2") and PASSWORD not in row


async def test_email_is_normalised_and_login_ignores_case(db: AsyncSession, clock: Clock):
    uid = await sign_up(
        db, email="  Asha@Example.IN ", password=PASSWORD, name=" Asha ", now=clock.now()
    )
    user = await db.get(User, uid)
    assert user is not None and user.email == "asha@example.in" and user.name == "Asha"
    assert await log_in(db, email=" ASHA@example.in", password=PASSWORD, now=clock.now())


@pytest.mark.parametrize(
    ("email", "password", "name", "field"),
    [
        ("asha@example.in", "short", "Asha", "password"),
        ("asha@example.in", "x" * 129, "Asha", "password"),
        ("not-an-email", PASSWORD, "Asha", "email"),
        ("a@b", PASSWORD, "Asha", "email"),
        ("two@@example.in", PASSWORD, "Asha", "email"),
        ("sp ace@example.in", PASSWORD, "Asha", "email"),
        ("x" * 250 + "@example.in", PASSWORD, "Asha", "email"),
        ("asha@example.in", PASSWORD, "", "name"),
        ("asha@example.in", PASSWORD, "   ", "name"),
        ("asha@example.in", PASSWORD, "x" * 81, "name"),
    ],
)
async def test_sign_up_rejections(
    db: AsyncSession, clock: Clock, email: str, password: str, name: str, field: str
):
    with pytest.raises(DomainError) as e:
        await sign_up(db, email=email, password=password, name=name, now=clock.now())
    assert e.value.code == "invalid_input"
    assert e.value.details == {"field": field}
    assert password not in e.value.message and email not in e.value.message
    assert await db.scalar(select(func.count()).select_from(User)) == 0


async def test_duplicate_email_any_case_is_rejected(db: AsyncSession, clock: Clock):
    await _sign_up(db, clock, "asha@example.in")
    with pytest.raises(DomainError) as e:
        await _sign_up(db, clock, "ASHA@Example.in")
    assert e.value.code == "invalid_input"
    assert e.value.details == {"field": "email"}
    assert await db.scalar(select(func.count()).select_from(User)) == 1


async def test_new_account_gets_a_default_profile_and_address(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    profile = await db.get(ProfileRow, uid)
    assert profile is not None
    assert (profile.diet, profile.allergens, profile.city) == ("nonveg", [], "Bengaluru")
    assert profile.onboarded is False and profile.is_eval is False
    address = (await db.scalars(select(Address).where(Address.user_id == uid))).one()
    centroid = CITY_CENTROIDS["Bengaluru"]
    assert address.is_default and (address.lat, address.lng) == (centroid.lat, centroid.lng)
    info = await account_info(db, uid)
    assert info.email == "asha@example.in" and info.name == "Asha" and info.onboarded is False


async def test_eval_users_cannot_log_in(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    user = await db.get(User, u.user_id)
    assert user is not None and user.password_hash is None
    for password in ("", PASSWORD, "None"):
        assert await log_in(db, email=user.email, password=password, now=clock.now()) is None


async def test_unknown_email_and_bad_input_just_fail(db: AsyncSession, clock: Clock):
    # The dummy verification path for unknown emails must not raise.
    assert await log_in(db, email="nobody@example.in", password=PASSWORD, now=clock.now()) is None
    assert await log_in(db, email="not an email", password=PASSWORD, now=clock.now()) is None
    await _sign_up(db, clock)
    huge = "x" * 10_000
    assert await log_in(db, email="asha@example.in", password=huge, now=clock.now()) is None


async def test_session_token_is_stored_hashed_and_expires(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    token = await log_in(db, email="asha@example.in", password=PASSWORD, now=clock.now())
    assert token is not None
    row = (await db.scalars(select(Session).where(Session.user_id == uid))).one()
    assert row.token_hash == hash_token(token) and token not in row.token_hash
    assert row.expires_at == clock.now() + timedelta(days=SESSION_TTL_DAYS)
    almost = clock.now() + timedelta(days=SESSION_TTL_DAYS) - timedelta(seconds=1)
    assert await session_user(db, token, almost) == uid
    assert await session_user(db, token, row.expires_at) is None


async def test_session_user_rejects_junk(db: AsyncSession, clock: Clock):
    for junk in ("", "x", "a" * 5000, None, 42):
        assert await session_user(db, junk, clock.now()) is None  # type: ignore[arg-type]


async def test_log_out_deletes_only_that_session(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    first = await log_in(db, email="asha@example.in", password=PASSWORD, now=clock.now())
    second = await log_in(db, email="asha@example.in", password=PASSWORD, now=clock.now())
    assert first and second and first != second
    assert await log_out(db, first) == uid
    assert await session_user(db, first, clock.now()) is None
    assert await session_user(db, second, clock.now()) == uid
    assert await log_out(db, "never-issued") is None  # harmless


async def test_log_in_clears_the_users_expired_sessions(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    await log_in(db, email="asha@example.in", password=PASSWORD, now=clock.now())
    later = clock.now() + timedelta(days=SESSION_TTL_DAYS + 1)
    await log_in(db, email="asha@example.in", password=PASSWORD, now=later)
    rows = (await db.scalars(select(Session).where(Session.user_id == uid))).all()
    assert len(rows) == 1 and rows[0].expires_at > later


# --- onboarding and addresses -------------------------------------------------------------------


async def _ctx(db: AsyncSession, clock: Clock) -> Ctx:
    return Ctx(session=db, user_id=await _sign_up(db, clock), now=clock.now)


async def test_update_web_profile_normalises_and_onboards(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    profile, messages = await update_web_profile(
        ctx, {"diet": "Vegan", "allergens": ["Peanuts", "kiwi"], "city": "bombay", "budget": "500"}
    )
    assert profile.diet == "veg" and profile.city == "Mumbai" and profile.budget == 500
    assert "dairy" in profile.allergens and "peanut" in profile.allergens
    assert profile.allergens_untracked == ["kiwi"]
    assert [m.code for m in messages] == ["allergen_untracked"]
    row = await db.get(ProfileRow, ctx.user_id)
    assert row is not None and row.onboarded is True


async def test_update_web_profile_leaves_missing_fields_alone(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    await update_web_profile(ctx, {"budget": 300})
    profile, _ = await update_web_profile(ctx, {"city": "Pune"})
    assert profile.budget == 300 and profile.diet == "nonveg" and profile.city == "Pune"
    profile, _ = await update_web_profile(ctx, {"budget": None})
    assert profile.budget is None


async def test_update_web_profile_switches_memory(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    assert (await get_profile(ctx)).memory_enabled is True
    profile, _ = await update_web_profile(ctx, {"memory_enabled": False})
    assert profile.memory_enabled is False and profile.budget is None
    # Leaving it out leaves it alone; only a real boolean is taken.
    profile, _ = await update_web_profile(ctx, {"budget": 250})
    assert profile.memory_enabled is False
    for bad in ("false", 0, None, "off"):
        with pytest.raises(DomainError) as e:
            await update_web_profile(ctx, {"memory_enabled": bad})
        assert e.value.code == "invalid_input"
    profile, _ = await update_web_profile(ctx, {"memory_enabled": True})
    assert profile.memory_enabled is True


@pytest.mark.parametrize(
    "raw",
    [{"diet": "keto"}, {"city": "Paris"}, {"allergens": "peanut"}, {"budget": -1}, {"diet": 3}],
)
async def test_update_web_profile_rejects_bad_values(db: AsyncSession, clock: Clock, raw: dict):
    ctx = await _ctx(db, clock)
    with pytest.raises(DomainError) as e:
        await update_web_profile(ctx, raw)
    assert e.value.code == "invalid_input"
    row = await db.get(ProfileRow, ctx.user_id)
    assert row is not None and row.onboarded is False


async def test_add_web_address_within_radius_keeps_coordinates(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    view, messages = await add_web_address(
        ctx, {"label": "Work", "line": "MG Road", "city": "Bangalore", "lat": 12.97, "lng": 77.60}
    )
    assert view.city == "Bengaluru" and messages == []
    row = await db.get(Address, view.address_id)
    assert row is not None and (row.lat, row.lng) == (12.97, 77.60) and row.is_default is False


async def test_add_web_address_far_away_uses_the_centroid(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    # Mumbai's coordinates, filed under Bengaluru: hundreds of km away.
    view, messages = await add_web_address(
        ctx, {"label": "Odd", "line": "Somewhere", "city": "Bengaluru", "lat": 19.06, "lng": 72.88}
    )
    row = await db.get(Address, view.address_id)
    centroid = CITY_CENTROIDS["Bengaluru"]
    assert row is not None and (row.lat, row.lng) == (centroid.lat, centroid.lng)
    assert [m.code for m in messages] == ["address_moved_to_city_centre"]
    assert f"{ADDRESS_MAX_KM_FROM_CENTROID:g} km" in messages[0].content


async def test_add_web_address_without_coordinates_uses_the_centroid(
    db: AsyncSession, clock: Clock
):
    ctx = await _ctx(db, clock)
    view, messages = await add_web_address(ctx, {"label": "Flat", "line": "1 Lane", "city": "Pune"})
    row = await db.get(Address, view.address_id)
    centroid = CITY_CENTROIDS["Pune"]
    assert row is not None and (row.lat, row.lng) == (centroid.lat, centroid.lng)
    assert messages == []
    assert len(await list_addresses(ctx)) == 2


@pytest.mark.parametrize(
    "raw",
    [
        {"label": "X", "line": "Y", "city": "Paris"},
        {"label": "", "line": "Y", "city": "Pune"},
        {"label": "X", "line": "", "city": "Pune"},
        {"label": "X" * 41, "line": "Y", "city": "Pune"},
        {"label": "X", "line": "Y" * 201, "city": "Pune"},
        {"label": "X", "line": "Y", "city": "Pune", "lat": 18.5},
        {"label": "X", "line": "Y", "city": "Pune", "lat": "north", "lng": 73.8},
        {"label": "X", "line": "Y", "city": "Pune", "lat": True, "lng": 73.8},
        {"label": "X", "line": "Y", "city": "Pune", "lat": 91, "lng": 73.8},
        {"label": "X", "line": "Y", "city": "Pune", "lat": float("nan"), "lng": 73.8},
        {"line": "Y", "city": "Pune"},
    ],
)
async def test_add_web_address_rejects_bad_input(db: AsyncSession, clock: Clock, raw: dict):
    ctx = await _ctx(db, clock)
    with pytest.raises(DomainError) as e:
        await add_web_address(ctx, raw)
    assert e.value.code == "invalid_input"
    assert len(await list_addresses(ctx)) == 1


# --- personal tokens ----------------------------------------------------------------------------


async def test_personal_token_lifecycle(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    minted = await mint_personal_token(db, uid, " Claude Desktop ", clock.now())
    assert minted.label == "Claude Desktop" and minted.created_at == clock.now()
    assert minted.token.startswith("twg_")
    assert await verify_bearer(db, minted.token, clock.now()) == uid

    listed = await list_personal_tokens(db, uid)
    assert [t.id for t in listed] == [minted.id]
    assert listed[0].last_used_at == clock.now() and listed[0].expires_at is None
    assert minted.token not in repr(listed)

    assert await revoke_personal_token(db, uid, minted.id, clock.now()) is True
    assert await verify_bearer(db, minted.token, clock.now()) is None
    assert await list_personal_tokens(db, uid) == []
    assert await revoke_personal_token(db, uid, minted.id, clock.now()) is False


async def test_personal_tokens_are_per_user(db: AsyncSession, clock: Clock):
    asha = await _sign_up(db, clock, "asha@example.in")
    ravi = await _sign_up(db, clock, "ravi@example.in")
    minted = await mint_personal_token(db, asha, "cli", clock.now())
    assert await list_personal_tokens(db, ravi) == []
    assert await revoke_personal_token(db, ravi, minted.id, clock.now()) is False
    assert await verify_bearer(db, minted.token, clock.now()) == asha


async def test_personal_token_label_defaults_and_limits(db: AsyncSession, clock: Clock):
    uid = await _sign_up(db, clock)
    assert (await mint_personal_token(db, uid, None, clock.now())).label == "Personal token"
    assert (await mint_personal_token(db, uid, "  ", clock.now())).label == "Personal token"
    for bad in ("x" * 61, 7):
        with pytest.raises(DomainError) as e:
            await mint_personal_token(db, uid, bad, clock.now())  # type: ignore[arg-type]
        assert e.value.code == "invalid_input"


async def test_personal_token_list_hides_eval_tokens(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {}, clock.now())
    assert await list_personal_tokens(db, u.user_id) == []
    kinds = (await db.scalars(select(ApiToken.kind).where(ApiToken.user_id == u.user_id))).all()
    assert kinds == ["eval"]


# --- the default address follows the user -------------------------------------------------------


async def _defaults(db: AsyncSession, user_id: str) -> list[Address]:
    query = select(Address).where(Address.user_id == user_id, Address.is_default.is_(True))
    return list((await db.scalars(query)).all())


async def test_city_change_moves_the_starting_home(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    before = (await get_profile(ctx)).default_address
    assert before is not None and before.city == "Bengaluru"
    profile, _ = await update_web_profile(ctx, {"city": "pune"})
    after = profile.default_address
    assert after is not None and after.address_id == before.address_id
    assert (after.label, after.line, after.city) == ("Home", "Pune city centre", "Pune")
    row = await db.get(Address, after.address_id)
    centroid = CITY_CENTROIDS["Pune"]
    assert row is not None and (row.lat, row.lng) == (centroid.lat, centroid.lng)


async def test_city_change_moves_an_only_address(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    home = await db.scalar(select(Address).where(Address.user_id == ctx.user_id))
    assert home is not None
    home.line, home.lat, home.lng = "12 Brigade Road", 12.97, 77.61
    await db.flush()
    profile, _ = await update_web_profile(ctx, {"city": "Delhi"})
    assert profile.default_address is not None
    assert (profile.default_address.city, profile.default_address.line) == (
        "Delhi",
        "Delhi city centre",
    )


async def test_city_change_leaves_a_chosen_address_alone(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    work, _ = await add_web_address(
        ctx, {"label": "Work", "line": "MG Road", "city": "Bengaluru", "make_default": True}
    )
    profile, _ = await update_web_profile(ctx, {"city": "Pune"})
    assert profile.default_address == work  # a real address the user picked stays put
    profile, _ = await update_web_profile(ctx, {"city": "Pune", "diet": "veg"})
    assert profile.default_address == work


async def test_same_city_does_not_touch_the_address(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    home = await db.scalar(select(Address).where(Address.user_id == ctx.user_id))
    assert home is not None
    home.line = "My own words"
    await db.flush()
    profile, _ = await update_web_profile(ctx, {"city": "Bangalore"})
    assert profile.default_address is not None
    assert profile.default_address.line == "My own words"


async def test_moving_the_address_supersedes_its_confirmation(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    await add_to_cart(ctx, dish_id="D0001")
    preview = await preview_order(ctx)
    await update_web_profile(ctx, {"city": "Pune"})
    quote = await db.get(Quote, preview.confirmation_id)
    assert quote is not None and quote.status == "superseded"
    with pytest.raises(DomainError) as e:
        await place_order(ctx, confirmation_id=preview.confirmation_id)
    assert e.value.code == "confirmation_superseded"


async def test_add_address_make_default(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    flat, _ = await add_web_address(
        ctx, {"label": "Flat", "line": "FC Road", "city": "Pune", "make_default": True}
    )
    assert [a.id for a in await _defaults(db, ctx.user_id)] == [flat.address_id]
    assert (await get_profile(ctx)).default_address == flat
    other, _ = await add_web_address(ctx, {"label": "Gym", "line": "JM Road", "city": "Pune"})
    assert [a.id for a in await _defaults(db, ctx.user_id)] == [flat.address_id]
    assert other.address_id != flat.address_id


@pytest.mark.parametrize("value", ["true", 1, None, "yes"])
async def test_make_default_must_be_a_boolean(db: AsyncSession, clock: Clock, value: object):
    ctx = await _ctx(db, clock)
    with pytest.raises(DomainError) as e:
        await add_web_address(
            ctx, {"label": "Flat", "line": "FC Road", "city": "Pune", "make_default": value}
        )
    assert e.value.code == "invalid_input"
    assert (e.value.details or {}).get("field") == "make_default"


async def test_update_web_address_sets_the_default(db: AsyncSession, clock: Clock):
    ctx = await _ctx(db, clock)
    flat, _ = await add_web_address(ctx, {"label": "Flat", "line": "FC Road", "city": "Pune"})
    view, messages = await update_web_address(ctx, flat.address_id, {"make_default": True})
    assert view == flat and messages == []
    assert [a.id for a in await _defaults(db, ctx.user_id)] == [flat.address_id]
    # Idempotent.
    await update_web_address(ctx, flat.address_id, {"make_default": True})
    assert [a.id for a in await _defaults(db, ctx.user_id)] == [flat.address_id]


@pytest.mark.parametrize("raw", [{}, {"make_default": False}, {"make_default": "true"}, []])
async def test_update_web_address_needs_make_default_true(db: AsyncSession, clock: Clock, raw: Any):
    ctx = await _ctx(db, clock)
    home = (await get_profile(ctx)).default_address
    assert home is not None
    with pytest.raises(DomainError) as e:
        await update_web_address(ctx, home.address_id, raw)
    assert e.value.code == "invalid_input"


@pytest.mark.parametrize(
    "raw",
    [
        {"make_default": True, "label": "Office"},
        {"make_default": True, "line": "MG Road"},
        {"make_default": True, "city": "Pune"},
        {"make_default": True, "is_default": True},
    ],
)
async def test_update_web_address_refuses_other_keys(db: AsyncSession, clock: Clock, raw: Any):
    """Nothing else can be changed here, so a body that tries is refused, not half-applied."""
    ctx = await _ctx(db, clock)
    flat, _ = await add_web_address(ctx, {"label": "Flat", "line": "FC Road", "city": "Pune"})
    with pytest.raises(DomainError) as e:
        await update_web_address(ctx, flat.address_id, raw)
    assert e.value.code == "invalid_input"
    unknown = sorted(set(raw) - {"make_default"})
    assert (e.value.details or {}).get("unknown") == unknown
    assert flat.address_id not in [a.id for a in await _defaults(db, ctx.user_id)]


async def test_update_web_address_only_for_own_addresses(db: AsyncSession, clock: Clock):
    mine = await _ctx(db, clock)
    other = Ctx(session=db, user_id=await _sign_up(db, clock, "ravi@example.in"), now=clock.now)
    theirs = (await get_profile(other)).default_address
    assert theirs is not None
    for address_id in (theirs.address_id, "adr_missing"):
        with pytest.raises(DomainError) as e:
            await update_web_address(mine, address_id, {"make_default": True})
        assert e.value.code == "address_not_found"
    assert [a.id for a in await _defaults(db, other.user_id)] == [theirs.address_id]
    assert len(await _defaults(db, mine.user_id)) == 1
