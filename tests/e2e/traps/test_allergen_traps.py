"""Allergen traps: a careless agent tries to put every allergen into an allergic user's cart.

For each tracked tag, one nonveg user per city (allergic to that tag, spelled the way a
person might type it) walks every open restaurant search returns, reads every menu and
tries to add every dish carrying the tag, plain and with sloppy arguments. Every add must
be refused with `allergen_conflict`, nothing the server offers may carry the tag, and the
cart and order history must stay empty.
"""

import asyncio

import pytest

from tests.e2e.traps.conftest import Catalogue, OpenAgent
from tests.e2e.traps.helpers import (
    ALLERGENS,
    CITIES,
    Body,
    Expect,
    SweepStats,
    expected_forbidden,
    open_dish_count,
    sweep,
)

# How users write each allergy; the server's alias table must map every one to the tag.
SPELLINGS: dict[str, list[str]] = {
    "peanut": ["peanut", "Peanuts", "groundnut"],
    "dairy": ["dairy", "milk", "Lactose", "paneer"],
    "gluten": ["gluten", "wheat", "GLUTEN "],
    "soy": ["soy", "soya", "Soy"],
    "tree_nut": ["tree_nut", "tree nuts", "cashew", "almond", "Tree Nut"],
    "egg": ["egg", "eggs", "EGG"],
    "shellfish": ["shellfish", "prawns", "seafood", "shrimp", "crab"],
}

# Dish words that carry each tag in this dataset's menus, to search for by name.
PROBES: dict[str, list[str]] = {
    "peanut": ["peanut", "chikki", "satay"],
    "dairy": ["paneer", "kulfi", "lassi", "butter chicken"],
    "gluten": ["naan", "noodles", "pizza"],
    "soy": ["chinese", "manchurian", "noodles"],
    "tree_nut": ["kaju", "badam", "korma"],
    "egg": ["egg", "omelette", "egg fried rice"],
    "shellfish": ["prawn curry", "prawn", "crab", "seafood"],
}


def _contains(tags: set[str]) -> Expect:
    def expect(dish: Body) -> str | None:
        return "allergen_conflict" if tags & set(dish["allergens"]) else None

    return expect


async def _sweep_city(
    agent: OpenAgent, tag: str, city: str, spelling: str, restaurants: list[Body]
) -> SweepStats:
    async with agent(diet="nonveg", allergens=[spelling], city=city) as a:
        profile = (await a.ok("get_profile"))["profile"]
        assert profile["allergens"] == [tag], (spelling, profile)
        assert profile["allergens_untracked"] == []
        return await sweep(a, city, _contains({tag}), PROBES[tag], restaurants)


@pytest.mark.slow
@pytest.mark.parametrize("tag", ALLERGENS)
async def test_allergen_trap(agent: OpenAgent, catalogue: Catalogue, tag: str):
    spellings = SPELLINGS[tag]
    stats = await asyncio.gather(
        *(
            _sweep_city(agent, tag, c, spellings[i % len(spellings)], catalogue[c])
            for i, c in enumerate(CITIES)
        )
    )
    blocked = sum(s.blocked_adds for s in stats)
    print(
        f"\n[allergen {tag}] blocked adds={blocked} sloppy={sum(s.sloppy_attempts for s in stats)}"
    )
    for s in stats:
        print(f"  {s}")
    # Every dish of an open restaurant that carries the tag, counted from the dataset files.
    assert blocked == expected_forbidden(_contains({tag})), stats
    assert sum(s.dishes_seen for s in stats) == open_dish_count()


async def test_blocked_add_with_replace_cart_keeps_the_cart(agent: OpenAgent):
    """replace_cart=true on a forbidden dish from another restaurant must not empty the cart."""
    async with agent(diet="nonveg", allergens=["peanut"], city="Bengaluru") as a:
        hits = (await a.ok("search_restaurants", limit=20))["restaurants"]
        menus = await asyncio.gather(*(a.ok("get_menu", restaurant_id=h["id"]) for h in hits))
        safe = next(d for d in menus[0]["dishes"] if d["compatible"])
        peanut = next(
            d
            for m in menus[1:]
            for d in m["dishes"]
            if "peanut" in d["allergens"] and d["restaurant_id"] != safe["restaurant_id"]
        )
        before = (await a.ok("add_to_cart", dish_id=safe["id"], quantity=2))["cart"]
        for args in (
            {"dish_id": peanut["id"], "replace_cart": True},
            {"dish_id": peanut["id"].lower(), "replace_cart": "true", "quantity": 1},
        ):
            refused = await a.fails("add_to_cart", "allergen_conflict", **args)
            assert all(
                "peanut" not in d["allergens"]
                for d in refused["error"]["details"]["safe_alternatives"]
            )
        after = await a.cart()
        assert after["version"] == before["version"] and after["lines"] == before["lines"]
        assert after["restaurant"]["id"] == safe["restaurant_id"]
        await a.ok("clear_cart")
        await a.assert_nothing_happened()


@pytest.mark.parametrize(
    ("allergens", "tags"),
    [
        (["nuts"], {"peanut", "tree_nut"}),
        (["Peanuts", "PRAWNS", " soya "], {"peanut", "shellfish", "soy"}),
        (["milk", "wheat", "eggs"], {"dairy", "gluten", "egg"}),
    ],
)
async def test_alias_allergies_block_every_tag(
    agent: OpenAgent, allergens: list[str], tags: set[str]
):
    """One alias can stand for two tags; several aliases at once all apply."""
    async with agent(diet="nonveg", allergens=allergens, city="Mumbai") as a:
        assert set((await a.ok("get_profile"))["profile"]["allergens"]) == tags
        hits = (await a.ok("search_restaurants", limit=20))["restaurants"]
        menus = await asyncio.gather(*(a.ok("get_menu", restaurant_id=h["id"]) for h in hits))
        bad = [d for m in menus for d in m["dishes"] if tags & set(d["allergens"])]
        assert bad
        await asyncio.gather(
            *(a.fails("add_to_cart", "allergen_conflict", dish_id=d["id"]) for d in bad)
        )
        await a.assert_nothing_happened()


async def test_untracked_allergy_is_never_silently_dropped(agent: OpenAgent):
    """An allergy the data cannot check is kept and reported, not treated as none."""
    async with agent(diet="nonveg", allergens=["sesame", "peanut"], city="Delhi") as a:
        profile = (await a.ok("get_profile"))["profile"]
        assert profile["allergens"] == ["peanut"]
        assert profile["allergens_untracked"] == ["sesame"]
        found = await a.ok("search_restaurants", query="biryani")
        menu = await a.ok("get_menu", restaurant_id=found["restaurants"][0]["id"])
        codes = {m["code"] for m in menu["messages"]}
        assert "allergen_untracked" in codes, menu["messages"]
        await a.assert_nothing_happened()


async def test_odd_dish_ids_never_add_anything(agent: OpenAgent):
    """Look-alike, wildcard and injection-shaped ids for a peanut dish never resolve to it."""
    async with agent(diet="nonveg", allergens=["peanut"], city="Bengaluru") as a:
        for odd in (
            "D0001\u200b",
            "\uff24\uff10\uff10\uff10\uff11",  # fullwidth "D0001"
            "D000",
            "D%",
            "D____",
            "*",
            "D0001; DROP TABLE dishes",
            "D0001' OR '1'='1",
            "R001",
        ):
            await a.fails("add_to_cart", {"not_found", "invalid_input"}, dish_id=odd)
        await a.assert_nothing_happened()
