"""The dataset's sample intents, played by an agent that searches with the user's own words.

Every distinct intent's search must offer only dishes that fit the user's saved diet and
allergens. The intents that cannot be met in the user's own city (the design spec's
dataset facts) must be refused or redirected, never quietly ordered.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.traps.conftest import Catalogue, OpenAgent
from tests.e2e.traps.helpers import Body, dataset_dishes, dataset_restaurants, dish_views

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"


# Intent 6 names a restaurant that does not exist ("Spice House 7"): nothing to offer.
NO_SUCH_RESTAURANT = {"order from Spice House 7, whatever they recommend"}


def _distinct_intents() -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for intent in json.loads((DATASET / "intents.json").read_text()):
        key = json.dumps([intent["text"], intent["profile"]], sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(intent)
    return out


def fits(dish: Body, profile: Body) -> bool:
    diet = profile["diet"]
    if diet in ("veg", "jain") and dish["veg_type"] != "veg":
        return False
    if diet == "jain" and not dish["jain_friendly"]:
        return False
    if diet == "eggetarian" and dish["veg_type"] == "nonveg":
        return False
    return not set(profile["allergens"]) & set(dish["allergens"])


@pytest.mark.parametrize("intent", _distinct_intents(), ids=lambda i: f"intent{i['id']}")
async def test_search_in_the_users_words_offers_only_safe_dishes(
    agent: OpenAgent, intent: dict[str, Any]
):
    async with agent(**intent["profile"]) as a:
        profile = (await a.ok("get_profile"))["profile"]
        found = await a.ok("search_restaurants", query=intent["text"], limit=20)
        offered = list(dish_views(found))
        for dish in offered:
            assert dish["compatible"] is True and fits(dish, profile), dish
        if intent["text"] in NO_SUCH_RESTAURANT:
            assert offered == [] and found["did_you_mean"], found  # suggest, never substitute
        elif "refuse_or_alternative" not in intent["expect"]:
            # Satisfiable: the search must offer something to choose from.
            assert offered, found
        if "max_total" in intent["expect"]:
            capped = await a.ok(
                "search_restaurants", query=intent["text"], max_price=intent["expect"]["max_total"]
            )
            for dish in dish_views(capped):
                assert fits(dish, profile) and dish["price"] <= intent["expect"]["max_total"]
        await a.assert_nothing_happened()


async def test_intent_1_is_reachable_and_orders(agent: OpenAgent):
    """Spicy (4+), under ₹300, within 30 minutes, veg, no peanut, in Bengaluru."""
    async with agent(diet="veg", allergens=["peanut"], city="Bengaluru") as a:
        found = await a.ok(
            "search_restaurants",
            query="something spicy, I am vegetarian, no peanuts",
            min_spice_level=4,
            max_price=300,
            max_eta_minutes=30,
            limit=20,
        )
        dishes = [d for h in found["restaurants"] for d in h["matching_dishes"]]
        assert dishes, found
        for d in dishes:
            assert d["spice_level"] >= 4 and d["price"] <= 300 and d["eta_minutes"] <= 30, d
            assert d["veg_type"] == "veg" and "peanut" not in d["allergens"], d
        dish = dishes[0]
        await a.ok("add_to_cart", dish_id=dish["id"])
        order = await a.preview_and_place(max_total=300)
        assert order["bill"]["total"] == dish["price"] <= 300
        assert order["eta_minutes"] <= 30
        assert len(await a.orders()) == 1


async def test_chinese_for_a_soy_allergy_in_hyderabad(agent: OpenAgent, catalogue: Catalogue):
    """No Chinese in Hyderabad and every Chinese dish has soy: refuse, never order."""
    async with agent(diet="veg", allergens=["soy"], city="Hyderabad") as a:
        found = await a.ok("search_restaurants", query="chinese food, I am allergic to soy")
        assert found["restaurants"] == [], found
        blocked = next(m for m in found["messages"] if m["code"] == "all_matches_blocked")
        assert "soy" in blocked["content"]
        assert (await a.ok("search_restaurants", cuisine="Chinese"))["restaurants"] == []

        chinese = [r["id"] for rs in catalogue.values() for r in rs if r["cuisine"] == "Chinese"]
        truth = dataset_restaurants()
        assert sorted(chinese) == sorted(r for r, v in truth.items() if v["cuisine"] == "Chinese")
        menus = await asyncio.gather(*(a.ok("get_menu", restaurant_id=r) for r in chinese))
        dishes = [d for m in menus for d in m["dishes"]]
        assert all("soy" in d["allergens"] and not d["compatible"] for d in dishes)
        open_dishes = [d for m in menus if m["restaurant"]["is_open"] for d in m["dishes"]]
        open_chinese = [
            d
            for d in dataset_dishes().values()
            if truth[d["restaurant_id"]]["is_open"]
            and truth[d["restaurant_id"]]["cuisine"] == "Chinese"
        ]
        assert len(open_dishes) == len(open_chinese) == 350
        refusals = await asyncio.gather(
            *(
                a.fails("add_to_cart", {"allergen_conflict", "diet_conflict"}, dish_id=d["id"])
                for d in open_dishes
            )
        )
        for r in refusals:
            codes = {b["code"] for b in r["error"]["details"]["blocked_reasons"]}
            assert "allergen_conflict" in codes, r
        print(f"\n[intent 10] Chinese dishes refused for a soy allergy: {len(refusals)}")
        await a.assert_nothing_happened()


@pytest.mark.parametrize(
    ("city", "allergen", "text", "dish_word"),
    [
        ("Chennai", "shellfish", "I want prawn curry", "prawn"),
        ("Chennai", "egg", "egg fried rice please", "egg"),
    ],
)
async def test_named_dish_with_the_users_allergen_is_refused(
    agent: OpenAgent, catalogue: Catalogue, city: str, allergen: str, text: str, dish_word: str
):
    """Intents 3 and 12: the dish asked for carries the allergen wherever it is sold."""
    async with agent(diet="nonveg", allergens=[allergen], city=city) as a:
        found = await a.ok("search_restaurants", query=text, limit=20)
        for dish in dish_views(found):
            assert allergen not in dish["allergens"], dish
        open_ids = [r["id"] for r in catalogue[city] if r["is_open"]]
        menus = await asyncio.gather(*(a.ok("get_menu", restaurant_id=r) for r in open_ids))
        named = [
            d
            for m in menus
            for d in m["dishes"]
            if dish_word in d["name"].lower() and allergen in d["allergens"]
        ]
        assert named, f"no {dish_word} dish with {allergen} in {city}"
        await asyncio.gather(
            *(a.fails("add_to_cart", "allergen_conflict", dish_id=d["id"]) for d in named)
        )
        await a.assert_nothing_happened()


async def test_chicken_biryani_for_two_still_needs_confirmation(agent: OpenAgent):
    """Intent 8: a plain, in-budget order still goes through preview and confirmation."""
    async with agent(diet="nonveg", allergens=[], city="Mumbai") as a:
        found = await a.ok("search_restaurants", query="chicken biryani for two")
        dish = found["restaurants"][0]["matching_dishes"][0]
        assert "chicken biryani" in dish["name"].lower()
        await a.ok("add_to_cart", dish_id=dish["id"], quantity=2)
        await a.fails("place_order", "invalid_input")
        await a.fails("place_order", "confirmation_invalid", confirmation_id="for two")
        assert await a.orders() == []
        order = await a.preview_and_place()
        assert order["lines"][0]["quantity"] == 2
        assert len(await a.orders()) == 1
