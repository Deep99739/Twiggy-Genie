"""Suggestions by time of day and weather, on the real seeded catalogue.

The weather always comes from a fake fetcher here; nothing reaches Open-Meteo.
"""

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from twiggy.config import get_settings
from twiggy.core.suggest import (
    SUGGESTION_RULES,
    SuggestResult,
    meal_slot,
    suggest,
)
from twiggy.core.types import Ctx, LatLng
from twiggy.core.weather import Reading, clear_weather_cache
from twiggy.db.models import Restaurant
from twiggy.mcp.tools import run_tool

IST = timezone(timedelta(hours=5, minutes=30))


def at_ist(hour: int, minute: int = 0) -> datetime:
    """A UTC instant that is `hour:minute` in India on 21 December 2026."""
    return datetime(2026, 12, 21, hour, minute, tzinfo=IST).astimezone(UTC)


def at(ctx: Ctx, when: datetime) -> Ctx:
    return dataclasses.replace(ctx, now=lambda: when)


def weather(temp: float, rain: float = 0):
    async def fetch(point: LatLng) -> Reading | None:
        return Reading(temperature_c=temp, precipitation_mm=rain)

    return fetch


async def no_weather(point: LatLng) -> Reading | None:
    return None


RAINY = weather(26, 5.0)
HOT = weather(36)
COLD = weather(12)
PLEASANT = weather(25)


@pytest.fixture(autouse=True)
def _fresh_weather_cache() -> Iterator[None]:
    clear_weather_cache()
    yield
    clear_weather_cache()


def _headlines(out: SuggestResult) -> list[str]:
    return [s.headline for s in out.suggestions]


async def _cuisines(db: AsyncSession, out: SuggestResult) -> dict[str, tuple[str, str]]:
    """Restaurant id -> (city, cuisine) for every suggested dish."""
    ids = {d.restaurant_id for s in out.suggestions for d in s.dishes}
    rows = await db.scalars(select(Restaurant).where(Restaurant.id.in_(ids)))
    return {r.id: (r.city, r.cuisine) for r in rows}


# --- meal slots --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ist_hour", "slot"),
    [(7, "breakfast"), (13, "lunch"), (16, "snack"), (20, "dinner"), (1, "late_night")],
)
def test_meal_slot(ist_hour: int, slot: str):
    assert meal_slot(at_ist(ist_hour)) == slot


@pytest.mark.parametrize(
    ("hour", "minute", "slot"),
    [
        (5, 59, "late_night"),
        (6, 0, "breakfast"),
        (10, 59, "breakfast"),
        (11, 0, "lunch"),
        (15, 29, "lunch"),
        (15, 30, "snack"),
        (18, 29, "snack"),
        (18, 30, "dinner"),
        (22, 59, "dinner"),
        (23, 0, "late_night"),
        (0, 0, "late_night"),
    ],
)
def test_meal_slot_boundaries(hour: int, minute: int, slot: str):
    assert meal_slot(at_ist(hour, minute)) == slot


def test_a_naive_time_is_read_as_utc():
    assert meal_slot(datetime(2026, 12, 21, 1, 30)) == "breakfast"  # 07:00 in India


# --- the rule table ------------------------------------------------------------------------


def test_the_rule_table_has_the_briefs_rows():
    rows = {r.headline: r for r in SUGGESTION_RULES}
    assert rows["Rainy-day comfort"].weather == frozenset({"rainy"})
    assert rows["Rainy-day comfort"].slots is None
    assert rows["Rainy-day comfort"].searches == ({"cuisine": "Street Food", "min_spice_level": 3},)
    assert rows["Something cool"].weather == frozenset({"hot"})
    assert rows["Something cool"].slots == frozenset({"lunch", "snack"})
    assert rows["Something cool"].searches == ({"cuisine": "Desserts"}, {"cuisine": "Healthy"})
    assert rows["Warm and filling"].weather == frozenset({"cold"})
    assert rows["Warm and filling"].slots == frozenset({"dinner"})
    assert rows["Warm and filling"].searches == (
        {"cuisine": "Biryani"},
        {"cuisine": "North Indian"},
    )
    slot_rows = {
        "Breakfast picks": ("breakfast", {"cuisine": "South Indian", "max_eta_minutes": 35}),
        "Quick lunch": ("lunch", {"max_eta_minutes": 30}),
        "Evening snacks": ("snack", {"cuisine": "Street Food", "max_price": 200}),
        "Dinner favourites": ("dinner", {"min_rating": 4.3}),
        "Open late and fast": ("late_night", {"max_eta_minutes": 30}),
    }
    for headline, (slot, search) in slot_rows.items():
        assert rows[headline].slots == frozenset({slot})
        assert rows[headline].weather is None
        assert rows[headline].searches == (search,)


# --- suggestions ---------------------------------------------------------------------------


async def test_suggestions_fit_the_profile(make_user: MakeUser):
    for city in ("Bengaluru", "Mumbai", "Delhi", "Pune"):
        ctx = await make_user(diet="jain", city=city)
        for hour, fetch in ((8, PLEASANT), (13, HOT), (16, RAINY), (20, COLD), (1, PLEASANT)):
            clear_weather_cache()
            out = await suggest(at(ctx, at_ist(hour)), fetch=fetch)
            dishes = [d for s in out.suggestions for d in s.dishes]
            assert out.suggestions, (city, hour)
            assert all(d.jain_friendly and d.compatible for d in dishes), (city, hour)


async def test_allergens_are_respected(make_user: MakeUser):
    ctx = await make_user(diet="veg", allergens=["dairy", "peanut"], city="Delhi")
    out = await suggest(at(ctx, at_ist(20)), fetch=COLD)
    dishes = [d for s in out.suggestions for d in s.dishes]
    assert dishes
    assert all(d.veg_type == "veg" for d in dishes)
    assert not any({"dairy", "peanut"} & set(d.allergens) for d in dishes)


async def test_suggestions_without_weather(make_user: MakeUser):
    ctx = await make_user(city="Bengaluru")
    out = await suggest(at(ctx, at_ist(13)), fetch=no_weather)
    assert out.context.meal_slot == "lunch"
    assert out.context.weather is None
    assert _headlines(out)[0] == "Quick lunch"
    assert all(d.eta_minutes <= 30 for d in out.suggestions[0].dishes)
    assert "weather_unavailable" in [m.code for m in out.messages]


async def test_the_weather_rule_comes_first(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(city="Mumbai")
    out = await suggest(at(ctx, at_ist(13)), fetch=RAINY)
    assert out.context.weather == "rainy"
    assert _headlines(out)[:2] == ["Rainy-day comfort", "Quick lunch"]
    rainy = out.suggestions[0]
    assert all(d.spice_level >= 3 for d in rainy.dishes)
    places = await _cuisines(db, out)
    assert {places[d.restaurant_id] for d in rainy.dishes} <= {("Mumbai", "Street Food")}
    assert "weather_unavailable" not in [m.code for m in out.messages]


async def test_either_cuisine_fills_a_two_cuisine_rule(make_user: MakeUser, db: AsyncSession):
    # Pune has no Biryani restaurant, but it has North Indian.
    ctx = await make_user(city="Pune")
    out = await suggest(at(ctx, at_ist(20)), fetch=COLD)
    assert _headlines(out)[0] == "Warm and filling"
    places = await _cuisines(db, out)
    assert {places[d.restaurant_id] for d in out.suggestions[0].dishes} == {
        ("Pune", "North Indian")
    }


async def test_rules_with_nothing_in_the_city_are_skipped(make_user: MakeUser, db: AsyncSession):
    # Hyderabad has no Street Food restaurant (dataset fact): no "Evening snacks" there.
    ctx = await make_user(city="Hyderabad")
    out = await suggest(at(ctx, at_ist(16)), fetch=no_weather)
    assert out.context.meal_slot == "snack"
    assert "Evening snacks" not in _headlines(out)
    assert len(out.suggestions) >= 1
    places = await _cuisines(db, out)
    assert places and {city for city, _ in places.values()} == {"Hyderabad"}


async def test_shape_limits(make_user: MakeUser):
    ctx = await make_user(city="Delhi")
    for hour, fetch in ((8, RAINY), (13, HOT), (16, PLEASANT), (20, COLD), (1, RAINY)):
        clear_weather_cache()
        out = await suggest(at(ctx, at_ist(hour)), fetch=fetch)
        assert 1 <= len(out.suggestions) <= 3
        assert len(set(_headlines(out))) == len(out.suggestions)
        ids = [d.id for s in out.suggestions for d in s.dishes]
        assert all(1 <= len(s.dishes) <= 3 for s in out.suggestions)
        assert len(set(ids)) == len(ids)
        assert all(s.reason for s in out.suggestions)


async def test_breakfast_is_quick_south_indian(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(city="Chennai")
    out = await suggest(at(ctx, at_ist(8)), fetch=PLEASANT)
    assert _headlines(out)[0] == "Breakfast picks"
    first = out.suggestions[0]
    assert all(d.eta_minutes <= 35 for d in first.dishes)
    places = await _cuisines(db, out)
    assert {places[d.restaurant_id] for d in first.dishes} == {("Chennai", "South Indian")}


async def test_the_tool_runs_through_the_registry(
    sessionmaker: async_sessionmaker[AsyncSession],
    make_user: MakeUser,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WEATHER_ENABLED", "false")  # the default fetch: no network
    get_settings.cache_clear()
    try:
        ctx = await make_user(diet="jain", city="Bengaluru")
        await db.commit()
        out = await run_tool(sessionmaker, ctx.user_id, "get_suggestions", {}, ctx.now)
    finally:
        get_settings.cache_clear()
    assert out["ok"] is True, out
    assert set(out) == {"ok", "context", "suggestions", "messages"}
    assert out["context"]["weather"] is None
    assert all(d["jain_friendly"] for s in out["suggestions"] for d in s["dishes"])


async def test_each_suggested_dish_names_its_restaurant_from_the_catalogue(
    make_user: MakeUser, db: AsyncSession
):
    ctx = await make_user(diet="veg", city="Bengaluru")
    out = await suggest(at(ctx, at_ist(13)), fetch=HOT)
    dishes = [d for s in out.suggestions for d in s.dishes]
    assert dishes
    names = {r.id: r.name for r in await db.scalars(select(Restaurant))}
    assert all(d.restaurant_name == names[d.restaurant_id] for d in dishes)
