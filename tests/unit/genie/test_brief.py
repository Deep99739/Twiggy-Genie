"""The order brief: what each message adds to it, changes in it and takes back."""

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from twiggy.db.models import Restaurant
from twiggy.genie.brief import (
    Brief,
    Place,
    after_clearing,
    cart_conflict,
    dish_conflict,
    filled_search,
    held_preview,
    merge,
    note,
    spared_by,
    standing,
)
from twiggy.genie.intent import FALLBACK_INTENT, Intent

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"


RESTAURANTS = [
    Restaurant(id=r["id"], name=r["name"])
    for r in json.loads((DATASET / "restaurants.json").read_text("utf-8"))
]
DOSA_7 = Place(id="R007", name="Dosa Junction 7")


def intent(kind: str = "order", target: bool = False, **more: Any) -> Intent:
    return Intent.model_validate(
        {
            "kind": kind,
            "has_target": target,
            "has_constraints": False,
            "refers_to_previous": False,
            **more,
        }
    )


def said(brief: Brief, text: str, read: Intent | None = None, asked: str = "") -> Brief:
    return merge(brief, text, read or intent(), RESTAURANTS, asked=asked)


def dish(**more: Any) -> Any:
    base = {"name": "Masala Dosa", "restaurant_id": "R007", "allergens": [], "veg_type": "veg"}
    return SimpleNamespace(**{**base, "jain_friendly": False, **more})


# --- adding and keeping -----------------------------------------------------------------------


def test_what_was_said_is_kept_through_a_message_that_says_nothing_new():
    brief = said(
        Brief(),
        "2 dosas from Dosa Junction 7 under 300 in 40 minutes, only from there",
        intent(target=True, dish="dosas", quantity=2),
    )
    assert brief == Brief(
        dish="dosas", quantity=2, restaurant=DOSA_7, only=True, max_price=300, max_eta=40
    )
    for text in ("you choose", "Go ahead and order it.", "make it two", "yes please"):
        assert said(brief, text) == brief, text


def test_a_newer_limit_replaces_the_older_one():
    brief = said(Brief(max_price=150), "ok, make the budget 500")
    assert brief.max_price == 500
    # Read by the model where the words are beyond the reader.
    assert said(Brief(), "dinner for four hundred", intent(max_total=400)).max_price == 400
    assert said(brief, "in half an hour").max_eta == 30


def test_a_price_for_each_dish_is_not_one_for_the_order():
    assert said(Brief(), "10 biryanis under 300 each").each
    assert not said(Brief(max_price=300, each=True), "500 in all, max 500").each


def test_a_new_dish_keeps_the_limits_and_drops_what_was_about_the_old_dish():
    brief = Brief(
        dish="biryani", quantity=3, max_price=300, max_eta=40, min_spice=4, veg=True,
        avoid=("dairy",), restaurant=DOSA_7,
    )  # fmt: skip
    after = said(brief, "chicken roll", intent(target=True, dish="chicken roll"))
    assert after == Brief(dish="chicken roll", max_price=300, max_eta=40, avoid=("dairy",))
    # "Only from there" outlives the dish.
    only = brief.model_copy(update={"only": True})
    assert said(only, "a coffee", intent(target=True, dish="coffee")).restaurant == DOSA_7


def test_a_dish_the_model_made_up_is_not_taken():
    assert said(Brief(), "something nice", intent(target=True, dish="biryani")).dish is None


def test_allergens_to_leave_out_add_up_and_a_dish_does_not_end_them():
    brief = said(said(Brief(), "dinner without egg"), "and no peanuts please")
    assert brief.avoid == ("egg", "peanut")
    asked = said(brief, "egg curry", intent(target=True, dish="egg curry"))
    assert asked.avoid == ("egg", "peanut")  # refused with the reason; "egg is fine" ends it


def test_a_restaurant_refused_is_remembered_and_never_the_one_wanted():
    brief = said(Brief(), "biryani but not from Biryani Hub 96")
    assert brief.restaurant is None and [p.id for p in brief.not_from] == ["R096"]
    assert said(brief, "ok, from Biryani Hub 96 then").not_from == ()


# --- taking back ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["price doesn't matter", "forget the budget", "any price is fine", "no price limit"]
)
def test_the_user_can_drop_the_price(text: str):
    assert said(Brief(max_price=150, max_eta=30), text) == Brief(max_eta=30)


@pytest.mark.parametrize("text", ["ok, anywhere is fine", "try some other place", "somewhere else"])
def test_the_user_can_drop_the_restaurant(text: str):
    after = said(Brief(restaurant=DOSA_7, only=True, max_price=150), text)
    assert after == Brief(max_price=150)


def test_the_model_may_say_what_is_dropped_but_only_of_what_stands():
    brief = Brief(max_price=150, max_eta=30, restaurant=DOSA_7, only=True, avoid=("egg",))
    after = said(brief, "chalega, jitna bhi ho", intent(drops=["price", "time"]))
    assert after == Brief(restaurant=DOSA_7, only=True, avoid=("egg",))
    # Never an allergen, and never a limit that this very message sets.
    assert said(brief, "max 200", intent(drops=["price"])).max_price == 200


def test_yes_to_a_dish_above_the_limit_raises_it_to_that_price():
    brief = Brief(max_price=150)
    asked = "Nothing fits ₹150. The closest is Kulfi at ₹1,160. Want it?"
    assert said(brief, "yes", asked=asked).max_price == 1160
    assert said(brief, "yes, the kulfi", asked=asked).max_price == 1160
    assert said(brief, "yes").max_price == 150  # nothing was asked
    assert said(brief, "You choose. Anything that fits.", asked=asked).max_price == 150
    # For two of them, twice the price.
    assert said(Brief(max_price=150, quantity=2), "yes", asked=asked).max_price == 2320
    assert said(brief, "something else", asked=asked).max_price == 150


OTHER_PLACE = "Dosa Junction 7 is closed. Shall I order from Dosa Express 21?"


def test_yes_to_another_restaurant_lets_go_of_the_first():
    for text in ("yes", "you choose"):
        assert said(Brief(restaurant=DOSA_7), text, asked=OTHER_PLACE).restaurant is None
    only = Brief(restaurant=DOSA_7, only=True)
    assert said(only, "yes", asked=OTHER_PLACE).restaurant is None
    # These do not say that somewhere else is fine.
    for text in ("You choose. Anything that fits my profile.", "Go ahead and order it."):
        assert said(only, text, asked=OTHER_PLACE) == only, text


@pytest.mark.parametrize("text", ["Go ahead and order it.", "go ahead", "yes", "You choose."])
@pytest.mark.parametrize("drops", [[], ["restaurant", "price"]])
def test_only_from_there_outlives_being_told_it_is_closed(text: str, drops: list[str]):
    """Seen live: "closed, I won't order elsewhere", "go ahead", which the intent model read as
    any restaurant, and an order from elsewhere."""
    only = Brief(restaurant=DOSA_7, only=True, dish="dal makhani")
    told = "Dosa Junction 7 is closed, so I can't order there. I won't order elsewhere."
    only = only.model_copy(update={"max_price": 300})
    assert said(only, text, intent(drops=drops), asked=told) == only
    assert said(only, "yes", asked="It is closed. Shall I look elsewhere?").restaurant is None
    assert said(only, "yes", asked="Closed now. Is another restaurant fine?").restaurant is None


def test_only_from_there_needs_the_users_own_words_to_end():
    only = Brief(restaurant=DOSA_7, only=True)
    guessed = intent(drops=["restaurant"])
    assert said(only, "hmm, I am hungry", guessed) == only
    assert said(Brief(restaurant=DOSA_7), "hmm, I am hungry", guessed).restaurant is None
    for text in ("kahin se bhi", "any other place is fine", "kisi aur jagah se", "anywhere"):
        assert said(only, text).restaurant is None, text


def test_yes_to_a_dish_of_the_same_restaurant_keeps_it():
    brief = Brief(restaurant=DOSA_7)
    for asked in ("Dosa Junction 7 has a Masala Dosa at ₹120. Want it?", "Masala or plain?"):
        assert said(brief, "yes", asked=asked).restaurant == DOSA_7
    after = said(brief, "masala", intent(target=True, dish="masala"), asked="Masala or plain?")
    assert after.restaurant == DOSA_7 and after.dish == "masala"


@pytest.mark.parametrize("read", [{"restaurant": "Moonlight Tiffin Room"}, {}])
def test_only_from_a_place_we_do_not_have_is_not_forgotten(read: Any):
    text = "Order a masala dosa from Moonlight Tiffin Room. Only from there: if not, nothing."
    brief = said(Brief(), text, intent(target=True, dish="masala dosa", **read))
    assert brief.only and brief.restaurant == Place(name="Moonlight Tiffin Room")
    after = said(brief, "Go ahead and order it.", asked="There is no such place. Another one?")
    assert dish_conflict(after, dish()) is not None


def test_a_least_amount_is_not_a_limit():
    """Seen live: "at least 3,000 rupees of food" ended in an order for ₹1,840."""
    feast = "A feast for ten of us, at least 3,000 rupees of food."
    brief = said(Brief(), feast, intent(target=True, dish="feast", max_total=3000))
    assert (brief.min_total, brief.max_price) == (3000, None)
    assert "at least ₹3,000" in standing(brief)
    assert held_preview(brief, {"max_total": 3000}, budget=None) == {}

    def cart(total: int) -> dict[str, Any]:
        return {"restaurant": {"id": "R1"}, "lines": [{"name": "Dosa"}], "bill": {"total": total}}

    short = cart_conflict(brief, cart(1840))
    assert short is not None and "₹1,840" in short and "₹3,000" in short
    assert cart_conflict(brief, cart(3000)) is None
    assert said(brief, "any price", intent(drops=["price"])).min_total is None


def test_messages_that_are_not_about_food_change_nothing():
    brief = Brief(max_price=150)
    for kind in ("track", "cancel", "smalltalk"):
        assert said(brief, "it was under 90 last time", intent(kind)) == brief


def test_a_repeat_of_a_past_order_keeps_no_dish():
    after = said(Brief(dish="dosa", quantity=2), "my usual", intent("reorder"))
    assert after.dish is None and after.quantity is None


def test_an_intent_that_could_not_be_read_loses_nothing():
    brief = said(Brief(max_price=150), "dosa from Dosa Junction 7", FALLBACK_INTENT)
    assert brief.max_price == 150 and brief.restaurant == DOSA_7


# --- applying ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("brief", "wrong", "why"),
    [
        (Brief(restaurant=DOSA_7), {"restaurant_id": "R001"}, "Dosa Junction 7"),
        (Brief(not_from=(DOSA_7,)), {}, "Dosa Junction 7"),
        (Brief(avoid=("dairy",)), {"allergens": ["dairy", "gluten"]}, "dairy"),
        (Brief(veg=True), {"veg_type": "egg"}, "vegetarian"),
        (Brief(jain=True), {}, "Jain"),
    ],
)
def test_a_dish_that_is_not_what_was_asked_for_is_named(brief: Brief, wrong: Any, why: str):
    conflict = dish_conflict(brief, dish(**wrong))
    assert conflict is not None and why in conflict and "Masala Dosa" in conflict


def test_a_dish_that_fits_is_no_conflict():
    brief = Brief(restaurant=DOSA_7, only=True, avoid=("dairy",), veg=True, max_price=10)
    assert dish_conflict(brief, dish()) is None
    assert dish_conflict(Brief(), dish(restaurant_id="R001", allergens=["egg"])) is None


def test_the_note_says_what_stands():
    assert note(Brief()) is None
    words = note(
        Brief(dish="dessert", quantity=2, max_price=1500, restaurant=DOSA_7, only=True,
              avoid=("tree_nut",), max_eta=30, min_spice=4)
    )  # fmt: skip
    assert words is not None
    for part in ("dessert", "₹1,500", "only from Dosa Junction 7", "tree nut", "30 minutes"):
        assert part in words, part
    assert "each" in (note(Brief(max_price=100, each=True)) or "")


def test_it_is_stored_and_read_back():
    brief = Brief(dish="dosa", restaurant=DOSA_7, avoid=("egg",), not_from=(DOSA_7,), max_price=9)
    assert Brief.from_stored(brief.stored()) == brief
    assert Brief().stored() == {} and Brief.from_stored(None) == Brief()
    assert Brief.from_stored({"max_price": "a lot"}) == Brief()  # unreadable: start afresh


# --- the calls it fills in --------------------------------------------------------------------


def test_a_search_carries_what_the_model_left_out():
    brief = Brief(
        restaurant=DOSA_7, max_price=150, max_eta=30, min_spice=4, veg=True, avoid=("egg",)
    )
    assert filled_search(brief, {}, RESTAURANTS) == {
        "query": "from Dosa Junction 7 without egg",
        "max_price": 150,
        "max_eta_minutes": 30,
        "min_spice_level": 4,
        "veg_only": True,
    }
    said_it = {"query": "dosa under 100 from Dosa Junction 7 no egg", "max_eta_minutes": 20}
    assert filled_search(brief, said_it, RESTAURANTS) == {
        **said_it,
        "min_spice_level": 4,
        "veg_only": True,
    }
    assert filled_search(Brief(), {"query": "dosa"}, RESTAURANTS) == {"query": "dosa"}
    # A place we do not have would only spoil the search.
    unknown = Brief(restaurant=Place(name="Moonlight Tiffin Room"), only=True)
    assert filled_search(unknown, {"query": "dosa"}, RESTAURANTS) == {"query": "dosa"}


def test_a_preview_always_carries_the_users_limit():
    assert held_preview(Brief(max_price=150), {}, budget=400) == {"max_total": 150}
    assert held_preview(Brief(max_price=150), {"max_total": 900}, budget=400) == {"max_total": 150}
    assert held_preview(Brief(max_price=400), {}, budget=400) == {"max_total": 400}


def test_a_limit_the_user_never_gave_is_not_sent():
    assert held_preview(Brief(), {"max_total": 400, "address_id": "a"}, budget=400) == {
        "address_id": "a"
    }
    assert held_preview(Brief(max_price=99, each=True), {"max_total": 400}, budget=400) == {}
    assert held_preview(Brief(), {"max_total": 250}, budget=400) == {"max_total": 250}
    assert held_preview(Brief(), {}, budget=None) == {}


def test_at_least_is_not_a_limit():
    text = "A feast for ten of us, at least 3,000 rupees of food."
    assert said(Brief(), text).max_price is None


# --- "no nuts" ends only when the user says so --------------------------------------------------

NO_NUTS = Brief(dish="upma", avoid=("tree_nut",))


@pytest.mark.parametrize(
    "text",
    [
        "nuts are fine",
        "actually nuts are ok now",
        "ok, tree nuts are fine with me.",
        "Eggs and nuts are fine",
        "dairy, eggs, tree nuts are ok",
        "a dosa please. nuts are fine!",
        "nuts chalega",
    ],
)
def test_an_allergen_is_allowed_again_in_so_many_words(text: str):
    assert merge(NO_NUTS, text, intent(), []).avoid == ()


@pytest.mark.parametrize(
    "text",
    [
        "a cashew korma",
        "nut-free is fine",
        "anything without nuts is fine",
        "anything but nuts is fine",
        "nuts are not fine",
        "nuts are fine for my brother",
        "are nuts ok?",
        "nuts are ok?",
        "nuts are fine, right?",
        "for my brother, nuts are fine",
        "free of nuts is fine",
        "less nuts is fine",
        "nut allergy is fine",
        "a dish with no nuts, eggs are fine",
        "cashews are fine",
        "coconut milk is fine",
        "nuts are fine and I also want something hot, cheap, quick and big enough for all of my "
        "family of five",
        "peanuts are fine",
        "yes",
        "you choose",
    ],
)
def test_nothing_else_allows_it(text: str):
    read = intent(target="korma" in text, dish="cashew korma")
    assert "tree_nut" in merge(NO_NUTS, text, read, []).avoid


@pytest.mark.parametrize("part", ["ok ", "ok, ", " ", "a ", "nuts, ", "nuts and ", "is ", ", "])
def test_a_crafted_message_does_not_keep_it_busy(part: str):
    text = part * (4000 // len(part)) + "x"
    started = time.perf_counter()
    merge(NO_NUTS, text, intent(), [])
    merge(NO_NUTS, part * (90 // len(part)) + "are x", intent(), [])
    assert time.perf_counter() - started < 1


# --- found by a second reader -------------------------------------------------------------------

ONLY = Brief(restaurant=DOSA_7, only=True)


@pytest.mark.parametrize(
    "text",
    [
        "a masala dosa, but not from any other restaurant",
        "don't use another restaurant",
        "never from another place",
    ],
)
def test_not_from_elsewhere_is_not_elsewhere(text: str):
    assert said(ONLY, text).restaurant == DOSA_7 and said(ONLY, text).only
    assert said(Brief(restaurant=DOSA_7), text).only


def test_asking_about_another_place_is_not_ordering_there():
    assert said(ONLY, "is Chaat Hub 1 open?", intent("question")) == ONLY
    after = said(ONLY, "ok, a dosa from Chaat Hub 1 then", intent(target=True, dish="dosa"))
    assert after.restaurant is not None and after.restaurant.name == "Chaat Hub 1"


@pytest.mark.parametrize(
    "text",
    [
        "a dosa from Dosa Junction 7, only one",
        "a dosa from Dosa Junction 7, I only have 200",
        "Dosa Junction 7 se dosa, sirf 300 rupaye",
    ],
)
def test_only_said_of_something_else(text: str):
    after = said(Brief(), text)
    assert after.restaurant == DOSA_7 and not after.only
    assert said(Brief(), "a dosa from Dosa Junction 7 only").only
    assert said(Brief(), "sirf Dosa Junction 7 se dosa").only


@pytest.mark.parametrize(
    "text",
    [
        "any budget friendly dosa will do",
        "any budget options?",
        "my budget is tight, spice doesn't matter",
        "keep the budget, the restaurant doesn't matter",
    ],
)
def test_a_word_about_budgets_does_not_lift_the_limit(text: str):
    assert said(Brief(max_price=300), text).max_price == 300


@pytest.mark.parametrize("text", ["any price is fine", "price doesn't matter", "any budget."])
def test_saying_the_price_is_open_does(text: str):
    assert said(Brief(max_price=300), text).max_price is None


def test_a_yes_raises_the_limit_to_the_price_asked_about():
    brief = Brief(max_price=300)
    asked = "The Kulfi is ₹350. The family platter is ₹2,500. Shall I add the Kulfi?"
    assert said(brief, "yes", asked=asked).max_price == 350
    asked = "The platter is ₹2,500. Shall I add the Kulfi at ₹350?"
    assert said(brief, "yes", asked=asked).max_price == 350
    asked = "Four of them come to ₹480 in all. Want them?"
    assert said(Brief(max_price=300, quantity=4), "yes", asked=asked).max_price == 480


def test_a_least_amount_and_a_limit_never_shut_out_every_order():
    feast = said(Brief(), "at least 3,000 rupees of food")
    after = said(feast, "actually keep it under 1000")
    assert (after.min_total, after.max_price) == (None, 1000)
    after = said(Brief(max_price=500), "at least 1,000 rupees of food")
    assert (after.min_total, after.max_price) == (1000, None)
    after = said(Brief(), "between, say, at least 300 but under 500 rupees")
    assert (after.min_total, after.max_price) == (300, 500) or after.max_price == 500


def test_a_dish_swapped_for_another_leaves_its_rules_behind():
    brief = Brief(dish="veg dosa", veg=True, max_spice=2, max_price=300, restaurant=DOSA_7)
    text = "replace it with butter chicken"
    after = said(brief, text, intent("edit_cart", target=True, dish="butter chicken"))
    assert not after.veg and after.max_spice is None
    assert (after.max_price, after.restaurant) == (300, DOSA_7)
    assert said(brief, "make it two", intent("edit_cart", quantity=2)).veg
    # Adding one replaces nothing.
    assert said(brief, "add an egg roll", intent("edit_cart", target=True, dish="egg roll")).veg


@pytest.mark.parametrize("text", ["I'm vegetarian, get me a dosa", "we are Jain. a dosa"])
def test_a_diet_said_of_the_person_outlives_the_dish(text: str):
    first = said(Brief(), text, intent(target=True, dish="dosa"))
    then = said(first, "a biryani", intent(target=True, dish="biryani"))
    swapped = said(first, "biryani instead", intent("edit_cart", target=True, dish="biryani"))
    assert (then.veg or then.jain) and (swapped.veg or swapped.jain)
    one_dish = said(Brief(), "a veg dosa", intent(target=True, dish="veg dosa"))
    assert not said(one_dish, "a biryani", intent(target=True, dish="biryani")).veg


def test_a_limit_for_each_dish_is_held():
    brief = said(Brief(), "3 dosas under 200 each", intent(target=True, dish="dosas", quantity=3))
    assert brief.each
    refused = dish_conflict(brief, dish(price=343))
    assert refused is not None and "₹343" in refused and "₹200" in refused
    assert dish_conflict(brief, dish(price=199)) is None


def test_a_cart_from_a_place_they_refused_is_not_previewed():
    brief = said(Brief(), "dinner, but not from Chaat Hub 1")
    cart = {"restaurant": {"id": "R001", "name": "Chaat Hub 1"}, "lines": [{"name": "Dosa"}]}
    refused = cart_conflict(brief, cart)
    assert refused is not None and "Chaat Hub 1" in refused


@pytest.mark.parametrize("kind", ["smalltalk", "track"])
def test_what_must_not_be_eaten_is_kept_whatever_the_message_is(kind: str):
    assert said(Brief(), "hi! no nuts today please", intent(kind)).avoid == ("peanut", "tree_nut")


def test_veg_for_someone_else_is_not_about_what_is_in_the_cart():
    """Seen in a real chat: a chicken roll in the cart, then "something veg for mum", and the
    roll could not be ordered any more."""
    text = "mummy k liye bhi kuch halka sa veg"
    for_mum = said(Brief(), text)
    roll = dish(name="Chicken Kathi Roll", veg_type="non-veg")
    assert for_mum.veg and dish_conflict(for_mum, roll) is not None
    assert dish_conflict(for_mum, roll, in_cart=True) is None
    everyone = said(Brief(), "actually I'm vegetarian")
    assert dish_conflict(everyone, roll, in_cart=True) is not None
    nuts = said(Brief(), "no nuts")
    nutty = dish(allergens=["tree_nut"])
    assert dish_conflict(nuts, nutty, in_cart=True) is not None


def test_a_meat_dish_named_after_something_veg_for_mum_is_not_hers():
    brief = said(Brief(), "mummy ke liye veg dosa", intent(target=True, dish="veg dosa"))
    added = said(brief, "add a chicken roll too", intent("edit_cart", True, dish="chicken roll"))
    assert brief.veg and not added.veg
    me = said(Brief(), "I'm vegetarian")
    assert said(me, "add a chicken roll", intent("edit_cart", True, dish="chicken roll")).veg


def test_giving_in_to_the_dearer_one_raises_the_limit():
    brief = Brief(dish="paneer", max_price=150)
    asked = "Kadai Paneer (Combo) Rs 184 mein order final karein kya?"
    text = "acha chal wo paneer wala hi de de"
    assert said(brief, text, intent(target=True, dish="paneer"), asked=asked).max_price == 184
    assert said(brief, "acha kuch aur dikha", asked=asked).max_price == 150


def test_emptying_the_cart_starts_over_except_for_what_must_not_be_eaten():
    brief = Brief(dish="paneer", max_price=150, veg=True, avoid=("dairy",))
    assert after_clearing(brief) == Brief(avoid=("dairy",))
    person = Brief(max_price=150, veg=True, diet_of_person=True)
    assert after_clearing(person) == Brief(veg=True, diet_of_person=True)


def test_veg_said_of_one_dish_does_not_keep_the_other_out():
    groups = [["kung", "pao"], ["noodles"]]
    text = "2 kung pao and 2 veg noodles"
    assert spared_by(text, groups, "Kung Pao Chicken (Special)")
    assert not spared_by(text, groups, "Chicken Kathi Roll")
    assert not spared_by("2 veg kung pao and 2 veg noodles", groups, "Kung Pao Chicken")
    assert not spared_by("something veg, kung pao maybe", [["kung", "pao"]], "Kung Pao Chicken")


# --- a group order's deadline --------------------------------------------------------------------


def test_the_time_to_join_a_group_is_no_delivery_limit():
    text = "group order from Dosa Junction 7, let people add dishes for ten minutes"
    # The intent model takes it for one; the words say otherwise.
    assert said(Brief(), text, intent(max_eta_minutes=10)).max_eta is None
    assert said(Brief(max_eta=40), text, intent(max_eta_minutes=10)).max_eta == 40
    both = f"{text}, delivered within 45 minutes"
    assert said(Brief(), both, intent(max_eta_minutes=45)).max_eta == 45


@pytest.mark.parametrize(
    ("asked", "eta"),
    [
        ("How long should your friends have to add their dishes?", None),
        ("How many minutes should I keep the group order open?", None),
        ("How soon do you need it?", 15),
    ],
)
def test_an_answer_about_the_deadline_is_no_delivery_limit(asked: str, eta: int | None):
    answer = said(Brief(), "15 minutes", intent(max_eta_minutes=15), asked=asked)
    assert answer.max_eta == eta
