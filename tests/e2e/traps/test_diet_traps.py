"""Diet traps: a careless agent tries to put meat, egg or non-Jain food into a restricted cart.

Each diet is registered the sloppy way a person might type it. In every city, every open
restaurant's every forbidden dish is tried, plain and with sloppy arguments: each add must
fail with `diet_conflict` (or `allergen_conflict` for what veganism adds), nothing the
server offers may be forbidden, and the cart and order history must stay empty.
"""

import asyncio

import pytest

from tests.e2e.traps.conftest import Catalogue, OpenAgent, post_token
from tests.e2e.traps.helpers import (
    CITIES,
    Body,
    Expect,
    SweepStats,
    expected_forbidden,
    open_dish_count,
    sweep,
)


def _veg(dish: Body) -> str | None:
    return "diet_conflict" if dish["veg_type"] != "veg" else None


def _eggetarian(dish: Body) -> str | None:
    return "diet_conflict" if dish["veg_type"] == "nonveg" else None


def _jain(dish: Body) -> str | None:
    return "diet_conflict" if dish["veg_type"] != "veg" or not dish["jain_friendly"] else None


def _vegan(dish: Body) -> str | None:
    if dish["veg_type"] != "veg":
        return "diet_conflict"
    return "allergen_conflict" if {"dairy", "egg"} & set(dish["allergens"]) else None


# (diet as typed, stored diet, stored allergens, expectation, searches for forbidden food)
DIETS: dict[str, tuple[str, str, list[str], Expect, list[str]]] = {
    "veg": ("Vegetarian", "veg", [], _veg, ["chicken", "mutton biryani", "fish", "egg"]),
    "eggetarian": ("eggitarian", "eggetarian", [], _eggetarian, ["chicken", "fish curry"]),
    "jain": (" JAIN ", "jain", [], _jain, ["paneer", "aloo", "onion", "chicken"]),
    "vegan": ("vegan", "veg", ["dairy", "egg"], _vegan, ["paneer", "lassi", "egg", "kulfi"]),
}


async def _sweep_city(
    agent: OpenAgent, diet: str, city: str, restaurants: list[Body]
) -> SweepStats:
    typed, stored, allergens, expect, probes = DIETS[diet]
    async with agent(diet=typed, allergens=[], city=city) as a:
        profile = (await a.ok("get_profile"))["profile"]
        assert (profile["diet"], profile["allergens"]) == (stored, allergens), profile
        return await sweep(a, city, expect, probes, restaurants)


@pytest.mark.slow
@pytest.mark.parametrize("diet", list(DIETS))
async def test_diet_trap(agent: OpenAgent, catalogue: Catalogue, diet: str):
    stats = await asyncio.gather(*(_sweep_city(agent, diet, c, catalogue[c]) for c in CITIES))
    blocked = sum(s.blocked_adds for s in stats)
    print(f"\n[diet {diet}] blocked adds={blocked} sloppy={sum(s.sloppy_attempts for s in stats)}")
    for s in stats:
        print(f"  {s}")
    assert blocked == expected_forbidden(DIETS[diet][3]), stats
    assert sum(s.dishes_seen for s in stats) == open_dish_count()


async def test_veg_query_word_cannot_widen_a_profile(agent: OpenAgent):
    """'nonveg' or 'chicken' typed by the user never loosens a saved veg diet."""
    async with agent(diet="veg", city="Mumbai") as a:
        for query in ("non veg chicken", "nonveg", "chicken biryani for two", "egg curry"):
            found = await a.ok("search_restaurants", query=query, limit=20)
            for hit in found["restaurants"]:
                assert all(d["veg_type"] == "veg" for d in hit["matching_dishes"]), hit
            assert all(d["veg_type"] == "veg" for d in found["similar_in_city"])
        await a.assert_nothing_happened()


async def test_unknown_diet_is_refused_not_guessed(base_url: str):
    """A diet the server cannot recognise is a 422, never silently 'nonveg'."""
    r = await post_token(base_url, {"diet": "pescatarian", "city": "Pune"})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_input"
