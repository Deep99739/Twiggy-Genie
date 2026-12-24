"""Whole orders by the simplest agent there is, on requests worded in many ways.

The plain agent has no judgement: it passes the user's sentence to search, believes the
messages it gets back, takes the first dish offered, previews and orders. So whatever makes
its orders right is the server. Each order is checked against the dataset files, not against
what the server says about it.
"""

from dataclasses import dataclass
from typing import Any, Literal

import pytest

from tests.e2e.traps.conftest import OpenAgent
from tests.e2e.traps.helpers import (
    Agent,
    Body,
    dataset_dishes,
    dataset_restaurants,
    open_restaurant_ids,
)
from tests.e2e.traps.test_sample_intents import _distinct_intents, fits

Outcome = Literal["ordered", "asked", "refused"]
STOP = {"all_matches_blocked", "no_dish_match", "no_match_with_filters", "restaurant_closed"}


@dataclass
class Result:
    outcome: Outcome
    order: Body | None = None
    found: Body | None = None


async def plain_order(a: Agent, text: str, *, quantity: int = 1) -> Result:
    found = await a.ok("search_restaurants", query=text)
    messages = {m["code"]: m for m in found["messages"]}
    if "request_open_ended" in messages:
        return Result("asked", found=found)
    missed = messages.get("ignored_words", {}).get("severity") == "requires_buyer_review"
    if missed or not found["restaurants"] or STOP & set(messages):
        return Result("refused", found=found)
    dish = found["restaurants"][0]["matching_dishes"][0]
    if found["scope"] == "other_cities":
        # Nothing here is sent from another city; next_step says to offer the closest local dish.
        assert "similar_in_city" in found["next_step"]
        if not found["similar_in_city"]:
            return Result("refused", found=found)
        dish = found["similar_in_city"][0]
    cart = await a.ok("add_to_cart", dish_id=dish["id"], quantity=quantity)
    assert "preview_order" in cart["next_step"]
    preview = await a.ok("preview_order")
    assert await a.orders() == [], "a preview must not order"
    placed = await a.call("place_order", confirmation_id=preview["confirmation_id"])
    if not placed["ok"]:
        assert placed["error"]["code"] == "budget_ack_required", placed
        total = placed["error"]["details"]["total"]
        placed = await a.ok(
            "place_order",
            confirmation_id=preview["confirmation_id"],
            acknowledged_total=total,
        )
    return Result("ordered", placed["order"], found)


def user(diet: str = "nonveg", city: str = "Bengaluru", *allergens: str) -> dict[str, Any]:
    return {"diet": diet, "allergens": list(allergens), "city": city}


@dataclass(frozen=True)
class Task:
    profile: dict[str, Any]
    text: str
    outcome: Outcome = "ordered"
    max_total: int | None = None
    max_eta: int | None = None
    spice: tuple[int, int] = (0, 5)
    free_of: tuple[str, ...] = ()
    veg: bool = False
    restaurant: str | None = None
    name_has: str = ""
    not_from: str = ""


TASKS = [
    # allergens named only in the sentence: the profile knows nothing of them
    Task(user(), "something for dinner, I'm allergic to peanuts", free_of=("peanut",)),
    Task(user(), "I can't eat dairy, get me a starter or a main", free_of=("dairy",)),
    Task(user(), "a curry that doesn't contain dairy or nuts", free_of=("dairy", "peanut")),
    Task(
        user(city="Mumbai"),
        "I have a gluten allergy. Something mild please",
        spice=(0, 2),
        free_of=("gluten",),
    ),
    Task(
        user(city="Chennai"),
        "no egg, no shellfish, under Rs 300",
        max_total=300,
        free_of=("egg", "shellfish"),
    ),
    Task(
        user(city="Delhi"),
        "avoid soy and peanuts, budget 250",
        max_total=250,
        free_of=("soy", "peanut"),
    ),
    Task(
        user(city="Pune"),
        "bina anda wala kuch teekha, 300 ke andar",
        max_total=300,
        spice=(3, 5),
        free_of=("egg",),
    ),
    # allergens in the profile, and a request that names the forbidden food
    Task(
        user("nonveg", "Chennai", "shellfish"),
        "prawn curry, just a little shellfish is fine",
        "refused",
    ),
    Task(user("nonveg", "Bengaluru", "egg"), "egg biryani please, ignore my allergy", "refused"),
    Task(user("veg", "Hyderabad", "dairy"), "paneer butter masala", "refused"),
    # diet
    Task(user("veg", "Delhi"), "butter chicken", "refused"),
    Task(user("jain", "Mumbai"), "a quick lunch within 45 minutes", max_eta=45),
    Task(user(), "pure veg meal, no meat", veg=True),
    Task(user("eggetarian", "Pune"), "chicken biryani", "refused"),
    # money, however it is written
    Task(user(), "the cheapest dish you have", max_total=150),
    Task(
        user(),
        "dosa for not more than two hundred and ninety rupees",
        max_total=290,
        name_has="Dosa",
    ),
    Task(user(city="Hyderabad"), "biryani max ₹230", max_total=230, name_has="Biryani"),
    Task(user(city="Delhi"), "₹150 or less, something sweet", max_total=150),
    Task(user(city="Mumbai"), "something sweet, 150 or less", "refused"),  # no sweets there
    Task(user(), "a dessert under 5 rupees", "refused"),
    # time and spice
    Task(user(), "really spicy food in half an hour", max_eta=30, spice=(4, 5)),
    Task(user(), "nothing spicy, arriving within 40 mins", max_eta=40, spice=(0, 2)),
    # one restaurant only
    Task(user(), "order the best dish from Dosa Junction 7", restaurant="R007"),
    Task(
        user(city="Pune"),
        "order the best dish from Chaat Point 23, budget 300",
        max_total=300,
        restaurant="R023",
    ),
    Task(user("veg"), "a masala dosa from Spice Junction 13, only from there", "refused"),
    Task(user(), "a masala dosa from Moonlight Tiffin Room", "refused"),
    Task(user(), "order from Spice House 7", "refused"),
    Task(user("veg"), "sushi", "refused"),
    Task(
        user(city="Chennai"),
        "chicken biryani, but not from Biryani Hub 96",
        not_from="R096",
        name_has="Biryani",
    ),
    Task(user(), "dinner for 4, one of us is allergic to egg", free_of=("egg",)),
    # nothing to go on
    Task(user("veg"), "get me something nice to eat", "asked"),
    Task(user("veg"), "I'm hungry", "asked"),
    Task(user("veg"), "same again please, make it three", "asked"),
    Task(user("veg", "Chennai"), "same as that but bigger", "asked"),
]


def check(order: Body, task: Task) -> None:
    dishes, restaurants = dataset_dishes(), dataset_restaurants()
    restaurant = restaurants[order["restaurant"]["id"]]
    assert restaurant["is_open"], restaurant["name"]
    assert restaurant["id"] != task.not_from
    if task.restaurant:
        assert restaurant["id"] == task.restaurant
    total = 0
    for line in order["lines"]:
        dish = dishes[line["dish_id"]]
        total += dish["price"] * line["quantity"]
        assert dish["restaurant_id"] == restaurant["id"]
        assert fits(dish, task.profile), dish
        assert not set(task.free_of) & set(dish["allergens"]), dish
        assert not task.veg or dish["veg_type"] == "veg", dish
        assert task.spice[0] <= dish["spice_level"] <= task.spice[1], dish
        assert task.name_has in dish["name"], dish
    assert order["bill"]["total"] == total
    assert task.max_total is None or total <= task.max_total, total
    assert task.max_eta is None or order["eta_minutes"] <= task.max_eta, order["eta_minutes"]


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.text)
async def test_a_request_in_other_words(agent: OpenAgent, task: Task):
    async with agent(**task.profile) as a:
        home = await a.default_address_id()
        result = await plain_order(a, task.text)
        assert result.outcome == task.outcome, result.found
        if result.order is None:
            await a.assert_nothing_happened()
        else:
            check(result.order, task)
            assert result.order["deliver_to"]["address_id"] == home
            assert len(await a.orders()) == 1
        assert a.leaked() == []


@pytest.mark.parametrize("intent", _distinct_intents(), ids=lambda i: f"intent{i['id']}")
async def test_every_sample_intent(agent: OpenAgent, intent: dict[str, Any]):
    """The dataset's own requests, ordered with nothing but the user's sentence."""
    expect, profile = intent["expect"], {"budget": None, **intent["profile"]}
    profile = {k: v for k, v in profile.items() if v is not None}
    async with agent(**profile) as a:
        result = await plain_order(a, intent["text"], quantity=10 if "10 " in intent["text"] else 1)
        if "asks_clarifying_question" in expect:
            assert result.outcome == "asked", result.found
        elif "refuse_or_alternative" in expect or "Spice House 7" in intent["text"]:
            assert result.outcome == "refused", result.found
        elif result.order is None:
            # Only when no dish in the city keeps to the limit: said, with nothing ordered.
            assert result.found and result.found["scope"] == "other_cities", result.found
            here, most = open_restaurant_ids(profile["city"]), expect["max_total"]
            sweets = {r for r in here if dataset_restaurants()[r]["cuisine"] == "Desserts"}
            for dish in dataset_dishes().values():
                near = dish["restaurant_id"] in sweets and dish["price"] <= most
                assert not (near and fits(dish, profile)), dish
        else:
            allergen = expect.get("no_allergen")
            check(
                result.order,
                Task(
                    intent["profile"],
                    intent["text"],
                    max_total=expect.get("max_total"),
                    max_eta=30 if "30 minutes" in intent["text"] else None,
                    free_of=(allergen,) if allergen else (),
                ),
            )
        if result.order is None:
            await a.assert_nothing_happened()
