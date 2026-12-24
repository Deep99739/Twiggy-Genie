"""What `Held` checks is what the server will act on, however the model wrote the call."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from twiggy.db.models import Dish
from twiggy.genie.brief import Brief, Place
from twiggy.genie.toolset import Held, for_model, status_line

RICE = Dish(
    id="D0010",
    restaurant_id="R001",
    name="Lemon Rice",
    veg_type="veg",
    allergens=["peanut"],
    jain_friendly=True,
)
NO_PEANUT = Brief(avoid=("peanut",))


async def find(dish_id: str) -> Dish | None:
    return RICE if dish_id == RICE.id else None


async def no_call(name: str, **args: Any) -> dict[str, Any]:
    raise AssertionError(f"{name} was called")


@pytest.mark.parametrize(
    "args",
    [
        {"dish_id": "D0010"},
        {"dish_id": " d0010 "},
        {"id": "D0010"},
        {"item_id": "D0010"},
        {"dishId": "D0010"},
        {"dish_id": "D0010", "id": "D0001"},
    ],
)
async def test_a_dish_is_checked_whatever_its_id_is_called(args: dict[str, Any]):
    _, refusal = await Held(brief=NO_PEANUT, dish=find).check(no_call, "add_to_cart", args)
    assert refusal is not None and "peanut" in refusal["error"]["message"]


async def test_a_dish_that_cannot_be_looked_up_is_not_added():
    held = Held(brief=NO_PEANUT, dish=find)
    _, refusal = await held.check(no_call, "add_to_cart", {"dish_id": "D9999"})
    assert refusal is not None


@pytest.mark.parametrize("answer", [{"ok": False, "error": {}}, {"ok": True}, {}])
async def test_a_cart_that_cannot_be_read_is_not_previewed(answer: dict[str, Any]):
    async def call(name: str, **args: Any) -> dict[str, Any]:
        return answer

    for brief in (NO_PEANUT, Brief(restaurant=Place(id="R001", name="Chaat Hub 1"))):
        _, refusal = await Held(brief=brief).check(call, "preview_order", {})
        assert refusal is not None and "could not be read" in refusal["error"]["message"]


async def test_the_limit_holds_under_any_name():
    held = Held(brief=Brief(max_price=300))
    args, _ = await held.check(no_call, "preview_order", {"budget": 900})
    assert args == {"max_total": 300}
    args, _ = await held.check(no_call, "search_restaurants", {"q": "dosa", "price_max": 900})
    assert args == {"query": "dosa", "max_price": 300}


async def test_what_the_tool_does_not_take_is_still_sent():
    """The server says it ignored it, which is how the model learns that it did not apply."""
    sent = {"query": "dosa", "allergens": ["peanut"]}
    assert (await Held().check(no_call, "search_restaurants", sent))[0] == sent


def test_the_model_reads_spice_in_words():
    menu = {"ok": True, "dishes": [{"name": "Dabeli", "spice_level": 2}, {"name": "Bhel Puri"}]}
    seen = for_model("get_menu", menu)["dishes"]
    assert seen[0]["spice"] == "medium" and "spice" not in seen[1]
    assert "spice" not in menu["dishes"][0]  # the user's cards get the server's own data


@pytest.mark.parametrize(
    ("status", "language", "want"),
    [
        (
            "PLACED",
            None,
            "Your order is placed, and Chaat Hub 1 has yet to accept it. About 20 minutes to go.",
        ),
        (
            "PREPARING",
            "hinglish",
            "Aapka order Chaat Hub 1 mein ban raha hai. Lagbhag 20 minute aur.",
        ),
        ("DELIVERED", None, "Your order from Chaat Hub 1 has been delivered."),
        ("LOST", None, None),
    ],
)
def test_where_an_order_is(status: str, language: str | None, want: str | None):
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)
    order = {
        "status": status,
        "restaurant": {"name": "Chaat Hub 1"},
        "estimated_delivery_at": (now + timedelta(minutes=20)).isoformat(),
    }
    assert status_line(order, now, language) == want


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("update_cart_item", {"dish_id": "D0001", "quantity": 0}),
        ("update_cart_item", {"dish_id": "D0001", "quantity": "0"}),
        ("update_cart_item", {"id": "D0001", "qty": 0}),
        ("clear_cart", {}),
        ("reorder", {"order_id": "ord_1"}),
    ],
)
async def test_nothing_leaves_the_cart_unasked_however_the_call_is_written(
    name: str, args: dict[str, Any]
):
    held = Held(in_cart={"D0001": 1}, may_replace=False, edits=False, reorders=False)
    _, refusal = await held.check(no_call, name, args)
    assert refusal is not None and refusal["error"]["code"] == "cart_kept"
    empty = Held(may_replace=False, edits=False, reorders=False)
    assert (await empty.check(no_call, name, args))[1] is None


async def test_a_places_number_is_not_a_price():
    """ "Chaat House 49 se" was once searched for dishes under ₹49."""
    held = Held(place_numbers=frozenset({"49"}), fill_search=False)
    args = {"restaurant_id": "R049", "max_price": 49}
    assert (await held.check(no_call, "get_menu", args))[0] == {"restaurant_id": "R049"}
    dear = {"restaurant_id": "R049", "max_price": 300}
    assert (await held.check(no_call, "get_menu", dear))[0] == dear
    asked = Held(brief=Brief(max_price=49), place_numbers=frozenset({"49"}), fill_search=False)
    assert (await asked.check(no_call, "get_menu", args))[0] == args


async def test_never_mind_does_not_lead_to_clearing_the_cart():
    held = Held(in_cart={"D0001": 1}, may_replace=False, edits=False, turned_down=True)
    _, refusal = await held.check(no_call, "clear_cart", {})
    assert refusal is not None and "do not ask about clearing" in refusal["error"]["message"]


# --- what must not be eaten, in every look at the food -------------------------------------------


async def test_an_allergy_for_this_order_is_in_every_search():
    """Seen with a real model: the second search of a turn found the guest a dairy dessert."""
    held = Held(brief=Brief(avoid=("dairy", "tree_nut"), max_price=300))
    first, _ = await held.check(no_call, "search_restaurants", {"query": "sweet"})
    second, _ = await held.check(no_call, "search_restaurants", {"query": "dessert"})
    assert first["query"] == "sweet without dairy and tree nut" and first["max_price"] == 300
    assert second == {"query": "dessert without dairy and tree nut"}  # it may look wider in price
    question = Held(brief=NO_PEANUT, fill_search=False)
    asked, _ = await question.check(no_call, "search_restaurants", {})
    assert asked == {"query": "without peanut"}


def test_a_dish_with_it_is_never_shown():
    held = Held(brief=NO_PEANUT)
    rice = {"id": "D0010", "name": "Lemon Rice", "allergens": ["peanut"]}
    dosa = {"id": "D0001", "name": "Masala Dosa", "allergens": []}
    menu = held.without_avoided("get_menu", {"ok": True, "dishes": [rice, dosa], "messages": []})
    assert menu["dishes"] == [dosa]
    assert "peanut" in menu["messages"][0]["content"]
    found = held.without_avoided(
        "search_restaurants",
        {
            "ok": True,
            "restaurants": [
                {"id": "R001", "matching_dishes": [rice, dosa]},
                {"id": "R002", "matching_dishes": [rice]},
                {"id": "R003", "matching_dishes": []},
            ],
            "similar_in_city": [rice],
        },
    )
    assert [(r["id"], r["matching_dishes"]) for r in found["restaurants"]] == [
        ("R001", [dosa]),
        ("R003", []),
    ]
    assert found["similar_in_city"] == []
    ideas = {"ok": True, "suggestions": [{"dishes": [rice, dosa]}, {"dishes": [rice]}]}
    assert held.without_avoided("get_suggestions", ideas)["suggestions"] == [{"dishes": [dosa]}]


def test_nothing_is_taken_out_when_nothing_is_avoided():
    menu = {"ok": True, "dishes": [{"id": "D0010", "allergens": ["peanut"]}]}
    assert Held().without_avoided("get_menu", menu) is menu
    cart = {"ok": True, "cart": {"lines": [{"allergens": ["peanut"]}]}}
    assert Held(brief=NO_PEANUT).without_avoided("view_cart", cart) is cart


def test_genie_is_not_shown_dishes_that_cannot_be_delivered():
    """Seen with a real model: no desserts in Mumbai, so it offered some from Pune."""
    far = {
        "ok": True,
        "scope": "other_cities",
        "restaurants": [{"id": "R047", "city": "Pune", "matching_dishes": [{"name": "Kulfi"}]}],
        "similar_in_city": [],
        "messages": [{"code": "no_match_in_city", "content": "Nothing in Mumbai matched."}],
    }
    assert for_model("search_restaurants", far)["restaurants"] == []
    assert far["restaurants"], "the user's own copy of the result is not changed"
    # One they named is shown: the model has to say where it is.
    named = {**far, "messages": [{"code": "far_restaurant", "content": "It is in Pune."}]}
    assert for_model("search_restaurants", named)["restaurants"]
