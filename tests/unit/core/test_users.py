import asyncio
import re
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from tests.support import Clock, find_dish
from twiggy.core.cart import add_to_cart
from twiggy.core.catalog import search_restaurants
from twiggy.core.errors import DomainError
from twiggy.core.quotes import preview_order
from twiggy.core.types import Ctx
from twiggy.core.users import (
    UNSET,
    add_address,
    create_eval_user,
    get_profile,
    list_addresses,
    resolve_address,
    set_default_address,
    update_profile,
)
from twiggy.db.models import Address, ApiToken, User
from twiggy.db.models import Profile as ProfileRow


async def test_create_eval_user(db: AsyncSession, clock: Clock):
    raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    u = await create_eval_user(db, raw, clock.now())
    assert re.fullmatch(r"twg_[A-Za-z0-9_-]{43}", u.token)
    assert re.fullmatch(r"usr_[0-9a-f]{24}", u.user_id)
    p = u.profile
    assert (p.diet, p.allergens, p.budget, p.city) == ("veg", ["peanut"], 500, "Bengaluru")
    assert p.default_address is not None
    assert (p.default_address.label, p.default_address.city) == ("Home", "Bengaluru")
    assert p.default_address.line == "Bengaluru city centre"
    assert u.warnings == []

    address = await db.get(Address, p.default_address.address_id)
    assert address is not None and address.is_default and address.user_id == u.user_id
    assert (address.lat, address.lng) == (12.968, 77.5871)
    assert re.fullmatch(r"adr_[0-9a-f]{24}", address.id)


async def test_create_eval_user_rows(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {"diet": "jain", "city": "Mumbai"}, clock.now())
    user = await db.get(User, u.user_id)
    assert user is not None
    assert user.email == f"eval+{u.user_id}@eval.twiggy.invalid"
    assert user.password_hash is None
    row = await db.get(ProfileRow, u.user_id)
    assert row is not None and row.is_eval and row.onboarded
    assert (row.diet, row.city) == ("jain", "Mumbai")
    token = (await db.scalars(select(ApiToken).where(ApiToken.user_id == u.user_id))).one()
    assert (token.kind, token.label) == ("eval", "eval")
    assert token.expires_at is not None
    assert (token.expires_at - clock.now()).days == 14
    assert re.fullmatch(r"tok_[0-9a-f]{24}", token.id)


async def test_loose_bodies(db: AsyncSession, clock: Clock):  # Review Focus 2
    raw = {
        "diet": "non-veg",
        "allergens": ["peanuts", "nuts"],
        "city": "Bangalore",
        "budget": "500",
    }
    u = await create_eval_user(db, raw, clock.now())
    p = u.profile
    assert (p.diet, p.allergens, p.city, p.budget) == (
        "nonveg",
        ["peanut", "tree_nut"],
        "Bengaluru",
        500,
    )

    e = await create_eval_user(db, {}, clock.now())
    p = e.profile
    assert (p.diet, p.allergens, p.budget, p.city) == ("nonveg", [], None, "Bengaluru")
    assert e.warnings

    v = await create_eval_user(db, {"diet": "vegan"}, clock.now())
    assert (v.profile.diet, v.profile.allergens) == ("veg", ["dairy", "egg"])

    for bad in ({"diet": "keto"}, {"city": "Kolkata"}, {"budget": -5}, {"allergens": "peanut"}):
        with pytest.raises(DomainError) as ei:
            await create_eval_user(db, bad, clock.now())
        assert ei.value.code == "invalid_input"


async def test_missing_fields_each_warn(db: AsyncSession, clock: Clock):
    e = await create_eval_user(db, {}, clock.now())
    text = " ".join(e.warnings).lower()
    for field in ("diet", "city", "allergens", "budget"):
        assert field in text


async def test_null_budget_is_no_budget_without_warning(db: AsyncSession, clock: Clock):
    raw = {"diet": "veg", "allergens": [], "city": "Pune", "budget": None}
    u = await create_eval_user(db, raw, clock.now())
    assert u.profile.budget is None
    assert u.warnings == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"diet": "Vegetarian"}, "veg"),
        ({"diet": "  NON VEG "}, "nonveg"),
        ({"diet": "eggitarian"}, "eggetarian"),
        ({"diet": "JAIN"}, "jain"),
    ],
)
async def test_diet_stored_canonical(
    db: AsyncSession, clock: Clock, raw: dict[str, Any], expected: str
):
    u = await create_eval_user(db, raw, clock.now())
    assert u.profile.diet == expected
    row = await db.get(ProfileRow, u.user_id)
    assert row is not None and row.diet == expected


@pytest.mark.parametrize(
    ("city", "expected"),
    [
        ("bombay", "Mumbai"),
        ("New  Delhi", "Delhi"),
        ("madras", "Chennai"),
        ("HYDERABAD", "Hyderabad"),
    ],
)
async def test_city_aliases(db: AsyncSession, clock: Clock, city: str, expected: str):
    u = await create_eval_user(db, {"city": city}, clock.now())
    assert u.profile.city == expected
    assert u.profile.default_address is not None
    assert u.profile.default_address.city == expected


async def test_vegan_merges_with_given_allergens(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {"diet": "vegan", "allergens": ["soya"]}, clock.now())
    assert u.profile.allergens == ["dairy", "egg", "soy"]


async def test_untracked_allergens_stored_and_warned(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {"allergens": ["peanut", "Mustard", "sesame"]}, clock.now())
    assert u.profile.allergens == ["peanut"]
    assert u.profile.allergens_untracked == ["mustard", "sesame"]
    assert any("mustard" in w and "sesame" in w for w in u.warnings)
    row = await db.get(ProfileRow, u.user_id)
    assert row is not None and row.allergens_untracked == ["mustard", "sesame"]


@pytest.mark.parametrize(
    ("budget", "expected"),
    [(0, 0), (1500, 1500), (" 750 ", 750), (300.0, 300), (10_000_000, 10_000_000)],
)
async def test_budget_accepted(db: AsyncSession, clock: Clock, budget: object, expected: int):
    u = await create_eval_user(db, {"budget": budget}, clock.now())
    assert u.profile.budget == expected


@pytest.mark.parametrize(
    "raw",
    [
        {"budget": True},
        {"budget": False},
        {"budget": -1},
        {"budget": 12.5},
        {"budget": "abc"},
        {"budget": "-5"},
        {"budget": "5_00"},
        {"budget": "12.5"},
        {"budget": [500]},
        {"budget": 10**12},
        {"budget": 10_000_001},
        {"budget": "10000001"},
        {"budget": "9" * 5000},
        {"budget": float("inf")},
        {"budget": float("nan")},
        {"allergens": [1, 2]},
        {"allergens": {"peanut": True}},
        {"diet": 3},
        {"diet": "keto"},
        {"city": ["Mumbai"]},
        {"city": "Kolkata"},
    ],
)
async def test_invalid_input(db: AsyncSession, clock: Clock, raw: dict[str, Any]):
    with pytest.raises(DomainError) as ei:
        await create_eval_user(db, raw, clock.now())
    assert ei.value.code == "invalid_input"
    assert ei.value.details is not None and "field" in ei.value.details


async def test_invalid_diet_and_city_list_allowed_values(db: AsyncSession, clock: Clock):
    with pytest.raises(DomainError) as ei:
        await create_eval_user(db, {"diet": "keto"}, clock.now())
    assert ei.value.details == {
        "field": "diet",
        "allowed": ["veg", "jain", "eggetarian", "nonveg", "vegan"],
    }
    with pytest.raises(DomainError) as ei:
        await create_eval_user(db, {"city": "Kolkata"}, clock.now())
    assert ei.value.details == {
        "field": "city",
        "allowed": ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"],
    }


async def test_invalid_input_adds_nothing(db: AsyncSession, clock: Clock):
    with pytest.raises(DomainError):
        await create_eval_user(db, {"diet": "veg", "budget": -1}, clock.now())
    assert not db.new
    assert (await db.scalars(select(User))).all() == []


async def test_unknown_keys_ignored(db: AsyncSession, clock: Clock):
    u = await create_eval_user(db, {"diet": "veg", "name": "x", "favourite": [1]}, clock.now())
    assert u.profile.diet == "veg"


async def test_get_profile(veg: Ctx):
    p = await get_profile(veg)
    assert (p.diet, p.allergens, p.city, p.budget) == ("veg", ["peanut"], "Bengaluru", None)
    assert p.default_address is not None and p.default_address.label == "Home"


async def test_update_profile(veg: Ctx):
    p = await update_profile(veg, diet="Non Veg", allergens=["milk", "sesame"], budget=800)
    assert (p.diet, p.allergens, p.allergens_untracked, p.budget) == (
        "nonveg",
        ["dairy"],
        ["sesame"],
        800,
    )
    row = await veg.session.get(ProfileRow, veg.user_id)
    assert row is not None and row.diet == "nonveg"

    p = await update_profile(veg, city="bombay")
    assert (p.city, p.budget, p.allergens) == ("Mumbai", 800, ["dairy"])

    p = await update_profile(veg, budget=None)
    assert p.budget is None
    p = await update_profile(veg, budget=UNSET)
    assert p.budget is None


async def test_update_profile_vegan_keeps_implied_allergens(veg: Ctx):
    p = await update_profile(veg, diet="vegan")
    assert (p.diet, p.allergens) == ("veg", ["dairy", "egg", "peanut"])


async def test_update_profile_rejects_bad_values(veg: Ctx):
    attempts = [
        update_profile(veg, diet="keto"),
        update_profile(veg, city="Kolkata"),
        update_profile(veg, budget=-3),
    ]
    for attempt in attempts:
        with pytest.raises(DomainError) as ei:
            await attempt
        assert ei.value.code == "invalid_input"
    p = await get_profile(veg)
    assert (p.diet, p.city, p.budget) == ("veg", "Bengaluru", None)


async def test_addresses(veg: Ctx):
    added = await add_address(veg, label="Work", line="MG Road", city="bangalore")
    assert added.city == "Bengaluru" and added.address_id.startswith("adr_")
    row = await veg.session.get(Address, added.address_id)
    assert row is not None and (row.lat, row.lng) == (12.968, 77.5871) and not row.is_default

    pinned = await add_address(veg, label="Gym", line="Juhu", city="Mumbai", lat=19.1, lng=72.83)
    row = await veg.session.get(Address, pinned.address_id)
    assert row is not None and (row.lat, row.lng) == (19.1, 72.83)

    views = await list_addresses(veg)
    assert [v.label for v in views][0] == "Home"
    assert {v.address_id for v in views} == {
        (await get_profile(veg)).default_address.address_id,  # type: ignore[union-attr]
        added.address_id,
        pinned.address_id,
    }

    with pytest.raises(DomainError) as ei:
        await add_address(veg, label="X", line="Y", city="Kolkata")
    assert ei.value.code == "invalid_input"


async def test_resolve_address(veg: Ctx):
    default = await resolve_address(veg, None)
    assert default.is_default and default.user_id == veg.user_id
    work = await add_address(veg, label="Work", line="MG Road", city="Bengaluru")
    assert (await resolve_address(veg, work.address_id)).id == work.address_id
    with pytest.raises(DomainError) as ei:
        await resolve_address(veg, "adr_doesnotexist")
    assert ei.value.code == "address_not_found"


async def test_address_isolation(make_user: MakeUser):
    a = await make_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    b = await make_user(diet="nonveg", city="Mumbai")
    a_address = await resolve_address(a, None)
    with pytest.raises(DomainError) as ei:
        await resolve_address(b, a_address.id)
    assert ei.value.code == "address_not_found"
    assert a_address.id not in {v.address_id for v in await list_addresses(b)}


# --- address changes are serialised per user ----------------------------------------------------


async def _committed_user_with_addresses(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, extra: int
) -> tuple[str, list[str]]:
    """A committed Bengaluru user with `extra` addresses besides Home: (user_id, all ids)."""
    async with sessionmaker() as s:
        raw = {"diet": "veg", "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        ctx = Ctx(session=s, user_id=user_id, now=clock.now)
        for n in range(extra):
            await add_address(ctx, label=f"A{n}", line=f"Road {n}", city="Bengaluru")
        ids = [v.address_id for v in await list_addresses(ctx)]
        await s.commit()
    return user_id, ids


async def _defaults(sessionmaker: async_sessionmaker[AsyncSession], user_id: str) -> list[str]:
    async with sessionmaker() as s:
        rows = await s.scalars(
            select(Address.id).where(Address.user_id == user_id, Address.is_default.is_(True))
        )
        return list(rows)


async def test_parallel_default_changes_never_deadlock(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    user_id, ids = await _committed_user_with_addresses(sessionmaker, clock, extra=3)

    async def make_default(address_id: str) -> str:
        async with sessionmaker() as s:
            view = await set_default_address(
                Ctx(session=s, user_id=user_id, now=clock.now), address_id
            )
            await s.commit()
            return view.address_id

    async def add_default(n: int) -> str:
        async with sessionmaker() as s:
            view = await add_address(
                Ctx(session=s, user_id=user_id, now=clock.now),
                label=f"New{n}",
                line=f"Lane {n}",
                city="Bengaluru",
                make_default=True,
            )
            await s.commit()
            return view.address_id

    calls = [make_default(ids[i % len(ids)]) for i in range(12)]
    calls += [add_default(n) for n in range(4)]
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert not [r for r in results if isinstance(r, BaseException)], results
    defaults = await _defaults(sessionmaker, user_id)
    assert len(defaults) == 1 and defaults[0] in results


async def test_a_city_change_and_default_changes_in_parallel(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    user_id, ids = await _committed_user_with_addresses(sessionmaker, clock, extra=0)

    async def move(city: str) -> None:
        async with sessionmaker() as s:
            await update_profile(Ctx(session=s, user_id=user_id, now=clock.now), city=city)
            await s.commit()

    async def add_default(n: int) -> None:
        async with sessionmaker() as s:
            await add_address(
                Ctx(session=s, user_id=user_id, now=clock.now),
                label=f"New{n}",
                line=f"Lane {n}",
                city="Pune",
                make_default=True,
            )
            await s.commit()

    results = await asyncio.gather(
        move("Pune"), add_default(1), move("Mumbai"), add_default(2), return_exceptions=True
    )
    assert not [r for r in results if isinstance(r, BaseException)], results
    assert len(await _defaults(sessionmaker, user_id)) == 1


# --- profiles saved under an older alias table ---------------------------------------------


async def _old_style(db: AsyncSession, ctx: Ctx, tracked: list[str], untracked: list[str]) -> None:
    """Store allergens as an older alias table left them, bypassing today's normaliser."""
    row = await db.get(ProfileRow, ctx.user_id)
    assert row is not None
    row.allergens, row.allergens_untracked = tracked, untracked
    await db.flush()


async def test_a_profile_is_read_with_todays_alias_table(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="nonveg", city="Chennai")
    await _old_style(db, ctx, [], ["jhinga", "sesame", "peanut, milk"])
    p = await get_profile(ctx)
    assert p.allergens == ["dairy", "peanut", "shellfish"]
    assert p.allergens_untracked == ["sesame"]  # only what still maps to nothing
    row = await db.get(ProfileRow, ctx.user_id)
    assert row is not None and row.allergens == []  # reads never write


async def test_an_old_style_profile_is_blocked_everywhere(make_user: MakeUser, db: AsyncSession):
    """Add, search and preview all check the effective allergens, not the stored ones."""
    ctx = await make_user(diet="nonveg", city="Chennai")
    prawn = await find_dish(db, city="Chennai", allergen="shellfish", open=True)
    await add_to_cart(ctx, dish_id=prawn.id)  # allowed: the profile has no allergens yet
    await _old_style(db, ctx, [], ["jhinga"])

    with pytest.raises(DomainError) as refused:
        await preview_order(ctx)
    assert refused.value.code == "allergen_conflict"
    with pytest.raises(DomainError) as refused:
        await add_to_cart(ctx, dish_id=prawn.id)
    assert refused.value.code == "allergen_conflict"
    found = await search_restaurants(ctx, query="prawn curry", limit=20)
    offered = [d for r in found.restaurants for d in r.matching_dishes]
    assert all("shellfish" not in d.allergens for d in offered)
    assert found.applied.allergens == ["shellfish"]


async def test_writes_still_store_the_normalised_split(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="nonveg")
    p = await update_profile(ctx, allergens=["jhinga", "peanut, sesame"])
    assert p.allergens == ["peanut", "shellfish"] and p.allergens_untracked == ["peanut, sesame"]
    row = await db.get(ProfileRow, ctx.user_id)
    assert row is not None
    assert (row.allergens, row.allergens_untracked) == (["peanut", "shellfish"], ["peanut, sesame"])
