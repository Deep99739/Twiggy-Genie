"""Whole sentences as people write them: what must be left out, limits, places not wanted."""

import json
from pathlib import Path

import pytest

from twiggy.core.catalog import Request, read_request
from twiggy.core.policy import allergen_tags
from twiggy.core.query_diet import DISH_HEADS
from twiggy.db.models import Restaurant

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"
RESTAURANTS = [
    Restaurant(id=r["id"], name=r["name"])
    for r in json.loads((DATASET / "restaurants.json").read_text("utf-8"))
]
NUTS = {"peanut", "tree_nut"}


def read(text: str) -> Request:
    return read_request(text, RESTAURANTS)


# (sentence, what is left out, the food that is left)
AVOID: list[tuple[str, set[str], list[str]]] = [
    # --- a reaction, before or after the food ---
    ("peanuts make me sick, get me a dessert", {"peanut"}, ["dessert"]),
    ("dessert please, dairy gives me hives", {"dairy"}, ["dessert"]),
    ("I get sick if I eat prawns, get me a curry", {"shellfish"}, ["curry"]),
    ("I get an allergic reaction to prawns, get me a curry", {"shellfish"}, ["curry"]),
    ("I react badly to milk, biryani please", {"dairy"}, ["biryani"]),
    ("biryani please, nuts will kill me", NUTS, ["biryani"]),
    ("cashews could kill my son, biryani for him", {"tree_nut"}, ["biryani"]),
    ("milk and eggs upset my stomach, a dosa", {"dairy", "egg"}, ["dosa"]),
    ("I'm sensitive to gluten, a dessert", {"gluten"}, ["dessert"]),
    ("dairy doesn't agree with me, biryani please", {"dairy"}, ["biryani"]),
    ("prawns are a problem for me, a curry please", {"shellfish"}, ["curry"]),
    ("I have a severe reaction to egg. fried rice", {"egg"}, ["fried", "rice"]),
    # --- not wanted ---
    ("dessert, nothing with peanuts please", {"peanut"}, ["dessert"]),
    ("biryani, nothing with egg in it", {"egg"}, ["biryani"]),
    ("a curry, nothing containing dairy or nuts", {"dairy", *NUTS}, ["curry"]),
    ("dessert w/o dairy", {"dairy"}, ["dessert"]),
    ("a dessert free of nuts", NUTS, ["dessert"]),
    ("a dessert free from dairy and egg", {"dairy", "egg"}, ["dessert"]),
    ("non-dairy dessert", {"dairy"}, ["dessert"]),
    ("dairyfree dessert", {"dairy"}, ["dessert"]),
    ("nutfree biryani", NUTS, ["biryani"]),
    ("stay away from soy, chinese please", {"soy"}, ["chinese"]),
    ("steer clear of peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("biryani, I can't tolerate lactose", {"dairy"}, ["biryani"]),
    ("I can't digest milk, a dosa please", {"dairy"}, ["dosa"]),
    ("shellfish is off limits, a curry", {"shellfish"}, ["curry"]),
    ("eggs are not allowed, fried rice", {"egg"}, ["fried", "rice"]),
    ("biryani, anything but nuts", NUTS, ["biryani"]),
    ("bhel puri, hold the peanuts", {"peanut"}, ["bhel", "puri"]),
    ("a dosa and leave out the dairy", {"dairy"}, ["dosa"]),
    ("chaat with zero peanuts", {"peanut"}, ["chaat"]),
    # --- saying what the allergy is ---
    ("alergic to peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("my allergy is only peanuts, chaat please", {"peanut"}, ["chaat"]),
    ("I have an allergy, shellfish. a curry", {"shellfish"}, ["curry"]),
    ("allergies: dairy, gluten. biryani", {"dairy", "gluten"}, ["biryani"]),
    ("I'm coeliac, a biryani please", {"gluten"}, ["biryani"]),
    ("biryani for my celiac friend", {"gluten"}, ["biryani"]),
    # --- more than one person ---
    (
        "one of us is allergic to gluten, another to dairy, biryani please",
        {"gluten", "dairy"},
        ["biryani"],
    ),
    (
        "I'm allergic to peanuts and my daughter to dairy, a dosa",
        {"peanut", "dairy"},
        ["dosa"],
    ),
    # --- Hinglish and Hindi ---
    ("moongfali se dikkat hai, chaat do", {"peanut"}, ["chaat"]),
    ("mujhe jhinge se problem hai, curry chahiye", {"shellfish"}, ["curry"]),
    ("anda mana hai, biryani chahiye", {"egg"}, ["biryani"]),
    ("मुझे मूंगफली से एलर्जी है, मिठाई चाहिए", {"peanut"}, ["dessert"]),
    ("बिना अंडे बिरयानी", {"egg"}, ["biryani"]),
    # --- the comma before the dish ---
    ("no eggs, chicken biryani please", {"egg"}, ["chicken", "biryani"]),
    ("I am allergic to cashews, biryani please", {"tree_nut"}, ["biryani"]),
    ("I'm allergic to eggs, mutton biryani please", {"egg"}, ["mutton", "biryani"]),
    ("I can't eat egg, mutton biryani for one", {"egg"}, ["mutton", "biryani"]),
    ("I am allergic to egg, chinese food please", {"egg"}, ["chinese"]),
    ("I am allergic to peanuts, paneer tikka salad", {"peanut"}, ["paneer", "tikka", "salad"]),
    ("no nuts, butter chicken please", NUTS, ["butter", "chicken"]),
    ("no peanuts, a prawn curry", {"peanut"}, ["prawn", "curry"]),
    # ...but a list is still a list
    ("allergic to egg, nuts, dairy, biryani", {"egg", "dairy", *NUTS}, ["biryani"]),
    ("no peanuts, dairy or egg, biryani please", {"peanut", "dairy", "egg"}, ["biryani"]),
    ("no nuts please, a snack", NUTS, []),
    ("no penuts please, bhel puri", {"peanut"}, ["bhel", "puri"]),
    ("allergic to pea nuts, chaat", {"peanut"}, ["chaat"]),
    ("a curry with no shelfish", {"shellfish"}, ["curry"]),
    ("nuts not allowed, dessert", NUTS, ["dessert"]),
    ("chaat, I have a severe peanut problem", {"peanut"}, ["chaat"]),
    ("a plant-based dessert", {"dairy", "egg"}, ["dessert"]),
    # --- wanted, and nothing to leave out ---
    ("a creamy curry, not spicy", set(), ["creamy", "curry"]),
    ("egg biryani, no problem if it takes long", set(), ["egg", "biryani"]),
    ("I'm sick of dosa, get me a prawn curry", set(), ["prawn", "curry"]),
    ("a paneer dish free of charge", set(), ["paneer"]),
]


@pytest.mark.parametrize(("text", "avoid", "food"), AVOID, ids=[t for t, *_ in AVOID])
def test_what_to_leave_out(text: str, avoid: set[str], food: list[str]):
    out = read(text)
    assert set(out.diet.exclude) == avoid
    left = [w for w in out.words if w not in {"sick", "charge", "problem", "long", "takes"}]
    assert left == food or avoid == set() and left[-len(food) :] == food


def test_an_allergy_in_words_nobody_thought_of_still_leaves_the_food_out():
    out = read("whenever I have prawns my throat swells up, get me a curry")
    assert out.diet.exclude == ("shellfish",) and out.words[-1] == "curry"
    # Two allergies, one of them unreadable, is said rather than guessed.
    assert read("I have a bad allergy, get me a biryani").allergy_unclear
    assert read("a biryani without egg. I have a bad allergy").allergy_unclear
    for clear in ("allergic to peanuts, biryani", "I have an allergy. no nuts please. a dosa"):
        assert not read(clear).allergy_unclear


def test_dish_heads_are_never_allergens():
    assert not [w for w in DISH_HEADS if allergen_tags(w)]


@pytest.mark.parametrize(
    ("text", "price"),
    [
        ("noodles, total should not be more than 200 rupees", 200),
        ("biryani but don't spend more than 250", 250),
        ("don't go over 250, biryani", 250),
        ("I don't want to pay more than 200, noodles", 200),
        ("noodles, it shouldn't cost more than ₹200", 200),
        ("biryani not exceeding 250", 250),
        ("my budget is only 200, noodles", 200),
        ("noodles, budget: 200", 200),
        ("I only have 200, noodles please", 200),
        ("I can spend 300, biryani", 300),
        ("biryani 200-250", 250),
        ("do sau rupaye tak noodles", 200),
        ("dhai sau ke andar biryani", 250),
        ("noodles under 2 hundred", 200),
        ("noodles, 200 each", 200),
        ("not a rupee over 300, biryani", 300),
        # Not limits.
        ("I want more than 200 rupees of food", None),
        ("order 50 biryanis", None),
        ("spice level 2 or less, noodles", None),
        ("noodles in 30-40 minutes", None),
    ],
)
def test_the_most_to_spend(text: str, price: int | None):
    assert read(text).limits.max_price == price


@pytest.mark.parametrize(
    ("text", "low", "high"),
    [
        ("spice level 2 or less, noodles", None, 2),
        ("noodles with spice level 3 max", None, 3),
        ("curry, spice level at least 4", 4, None),
        ("curry, spice level 4 or more", 4, None),
    ],
)
def test_a_spice_level_is_not_a_price(text: str, low: int | None, high: int | None):
    out = read(text)
    assert (out.spice.minimum, out.spice.maximum) == (low, high)
    assert not {"level", "spice"} & set(out.words)


@pytest.mark.parametrize(
    ("text", "named", "left_out"),
    [
        ("Chaat Hub 1 is too far, get me a dosa from another restaurant", None, "Chaat Hub 1"),
        ("last time Chaat Hub 1 was bad, get me a dosa from elsewhere", None, "Chaat Hub 1"),
        ("I hate Chaat Hub 1, get me a dosa", None, "Chaat Hub 1"),
        ("tired of Chaat Hub 1, a dosa please", None, "Chaat Hub 1"),
        ("Chaat Hub 1 was awful, a dosa", None, "Chaat Hub 1"),
        # Wanted, whatever else is said.
        ("a dosa from Chaat Hub 1", "Chaat Hub 1", None),
        ("a dosa from Chaat Hub 1, or elsewhere if it is closed", "Chaat Hub 1", None),
        ("if Chaat Hub 1 is too far, tell me. a dosa", "Chaat Hub 1", None),
        ("a dosa from Chaat Hub 1 and not from anywhere else", "Chaat Hub 1", None),
        ("Chaat Hub 1 was great, a dosa", "Chaat Hub 1", None),
    ],
)
def test_a_place_that_was_bad_is_not_wanted(text: str, named: str | None, left_out: str | None):
    out = read(text)
    assert (out.named.name if out.named else None) == named
    assert [r.name for r in out.left_out] == ([left_out] if left_out else [])


@pytest.mark.parametrize("part", ["peanuts, ", "peanuts and ", "nothing with ", "make me ", "not "])
def test_a_crafted_sentence_does_not_keep_it_busy(part: str):
    import time

    started = time.perf_counter()
    read(part * (500 // len(part)))
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize("text", ["meatless biryani", "meat-free biryani", "veggie biryani"])
def test_other_words_for_vegetarian(text: str):
    out = read(text)
    assert out.diet.veg_only and out.words == ["biryani"]


@pytest.mark.parametrize("text", ["no onion no garlic dinner", "a thali without onion and garlic"])
def test_no_onion_no_garlic_is_jain_food(text: str):
    assert read(text).diet.jain_only and "garlic" not in read(text).words


def test_a_misspelt_restaurant_is_the_one_with_its_number():
    out = read("order a dessert from Dosa Juncton 7")
    assert out.named is not None and out.named.id == "R007" and out.words == ["dessert"]
    assert read("order from Pizza Palace 7").named is None
    assert read("a masala dosa under 7").named is None


def test_one_thing_refused_and_another_fine():
    out = read("no beef, chicken is ok")
    assert out.diet.not_applied == ("no beef",) and "chicken" in out.words
