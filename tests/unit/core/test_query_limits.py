"""Limits written inside a search sentence, the way people and assistants write them."""

import json
import re

import pytest

from twiggy.core.catalog import read_request
from twiggy.core.lexicon import normalize_query
from twiggy.core.query_diet import parse_query_diet
from twiggy.core.query_limits import REQUEST_WORDS, read_limits, read_spice
from twiggy.db.seed import DATASET_DIR

# (query, highest price, longest delivery, what is left)
LIMITS: list[tuple[str, int | None, int | None, str]] = [
    ("a dessert under 150", 150, None, "a dessert"),
    ("a vegetarian dinner without dairy under 350", 350, None, "a vegetarian dinner without dairy"),
    ("biryani below ₹250", 250, None, "biryani"),
    ("biryani under Rs. 1,200", 1200, None, "biryani"),
    ("thali for less than 150 rupees", 150, None, "thali for"),
    ("no more than ₹150 for dessert", 150, None, "for dessert"),
    ("nothing over 200", 200, None, ""),
    ("dosa max 200", 200, None, "dosa"),
    ("dosa 200 max", 200, None, "dosa"),
    ("dosa for 200 or less", 200, None, "dosa for"),
    ("A dessert for 100 rupees or less.", 100, None, "A dessert for ."),
    ("my budget is 400, paneer", 400, None, "paneer"),
    ("paneer with a 400 rupee budget", 400, None, "paneer with a"),
    ("between 200 and 300 biryani", 300, None, "biryani"),
    ("₹300 biryani", 300, None, "biryani"),
    ("biryani within 1k", 1000, None, "biryani"),
    ("dosa under three hundred", 300, None, "dosa"),
    ("dosa under two hundred and fifty rupees", 250, None, "dosa"),
    ("fifty rupees snack", 50, None, "snack"),
    ("200 ke andar kuch teekha", 200, None, "kuch teekha"),
    ("biryani 200 se kam", 200, None, "biryani"),
    ("dosa 150 tak", 150, None, "dosa"),
    # time
    ("pizza delivered in 25 mins", None, 25, "pizza"),
    ("dosa within half an hour", None, 30, "dosa"),
    ("something here in under an hour", None, 60, "something here in"),
    (
        "order something spicy under 300 that arrives in 30 minutes",
        300,
        30,
        "order something spicy",
    ),
    ("30 min delivery", None, 30, "delivery"),
    ("dosa arriving within 30", None, 30, "dosa"),
    ("not more than 45 minutes, idli", None, 45, ", idli"),
    ("aadhe ghante mein dosa", None, 30, "dosa"),
    # numbers that are not limits
    ("Dosa Junction 7", None, None, "Dosa Junction 7"),
    (
        "order 10 paneer biryanis for the office",
        None,
        None,
        "order 10 paneer biryanis for the office",
    ),
    ("chicken biryani for 2", None, None, "chicken biryani for 2"),
    ("dinner within 15 km", None, None, "dinner within 15 km"),
    ("biryani no less than 300", None, None, "biryani"),
    ("a feast for ten, at least 3,000 rupees of food", None, None, "a feast for ten, of food"),
    ("masala dosa", None, None, "masala dosa"),
    ("", None, None, ""),
]


@pytest.mark.parametrize(("query", "price", "eta", "rest"), LIMITS, ids=[q for q, *_ in LIMITS])
def test_limits(query: str, price: int | None, eta: int | None, rest: str):
    out = read_limits(query)
    assert (out.max_price, out.max_eta, out.rest) == (price, eta, rest)


@pytest.mark.parametrize(
    ("query", "least", "most"),
    [
        ("a feast, at least 3,000 rupees of food", 3000, None),
        ("food worth minimum 500 rs", 500, None),
        ("kam se kam 1000 rupaye ka khana", 1000, None),
        ("at least 300 but under 500 rupees", None, 500),
        ("at least 4 dosas", None, None),
        ("dinner under 300", None, 300),
    ],
)
def test_the_least_to_spend_is_not_a_limit(query: str, least: int | None, most: int | None):
    out = read_limits(query)
    assert (out.min_total, out.max_price) == (least, most)


@pytest.mark.parametrize(
    ("query", "rating"),
    [
        ("rated above 4.5 biryani", 4.5),
        ("4 star dosa", 4.0),
        ("dosa 4+ stars", 4.0),
        ("best rated dosa", None),
    ],
)
def test_rating(query: str, rating: float | None):
    assert read_limits(query).min_rating == rating


@pytest.mark.parametrize(
    ("query", "low", "high", "words"),
    [
        ("something spicy", 3, None, ()),
        ("very spicy curry", 4, None, ("curry",)),
        ("less spicy paneer", None, 2, ("paneer",)),
        ("paneer, not too spicy", None, 2, ("paneer",)),
        ("mild dosa", None, 2, ("dosa",)),
        ("no spice please", None, 2, ()),
        ("i don't want anything spicy", None, 2, ()),
        ("medium spicy noodles", None, 3, ("noodles",)),
        ("kam teekha biryani", None, 2, ("biryani",)),
        ("kuch teekha", 3, None, ()),
        ("masala dosa", None, None, ("masala", "dosa")),
    ],
)
def test_spice(query: str, low: int | None, high: int | None, words: tuple[str, ...]):
    left = parse_query_diet(normalize_query(read_limits(query).rest)).words
    spice = read_spice([w for w in left if w not in REQUEST_WORDS - {"very"}])
    assert (spice.minimum, spice.maximum, spice.words) == (low, high, words)


@pytest.mark.parametrize(
    ("query", "excluded"),
    [
        ("no spice or peanuts", {"peanut"}),
        ("without spice, nuts and egg", {"peanut", "tree_nut", "egg"}),
        ("nothing spicy or with peanuts", {"peanut"}),
        ("not spicy, onion, egg", {"egg"}),
        ("no spice & no dairy", {"dairy"}),
        ("without spice, any peanuts", {"peanut"}),
        ("no spice and any nuts", {"peanut", "tree_nut"}),
        ("without spice, peanuts in it", {"peanut"}),
        ("no spice, egg curry", {"egg"}),
        ("No Spice, Onion AND Peanuts", {"peanut"}),
        ("NO SPICE OR PEANUTS", {"peanut"}),
        ("not spicy, peanuts in it please", {"peanut"}),
        ("not too spicy, egg curry", set()),
        ("no nuts under 300 or egg", {"peanut", "tree_nut", "egg"}),
        ("no nuts, in 30 minutes, no egg", {"peanut", "tree_nut", "egg"}),
    ],
)
def test_taking_limits_out_never_loses_an_allergen(query: str, excluded: set[str]):
    request = read_request(query)
    assert set(request.diet.exclude) == excluded
    if "spic" in query:
        assert request.spice.maximum == 2


def test_a_list_of_allergens_before_less_spicy_is_still_excluded():
    diet = parse_query_diet(normalize_query(read_limits("egg and nut less spicy").rest))
    assert set(diet.exclude) == {"egg", "peanut", "tree_nut"}


def test_no_request_word_is_food_or_a_name():
    """Dropping a menu word would silently change what is searched for."""
    menu = {
        word
        for name in ("restaurants", "dishes")
        for row in json.loads((DATASET_DIR / f"{name}.json").read_text())
        for text in (row["name"], row.get("cuisine", ""))
        for word in re.findall(r"[a-z]+", text.lower())
    }
    assert menu & REQUEST_WORDS == set()


# --- how long a group order stays open -----------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "minutes"),
    [
        ("start a group order at Dosa Junction 7, let people add dishes for ten minutes", 10),
        ("group order from Chaat Hub 1, keep it open for 20 min", 20),
        ("group order, close it in 15 minutes", 15),
        ("it closes in 15 mins", 15),
        ("lock it after half an hour", 30),
        ("give everyone 10 minutes", 10),
        ("they have 10 minutes to add their food", 10),
        ("friends get 25 minutes to choose", 25),
        ("10 minute tak sabko add karne do", 10),
        ("15 min ke liye khula rakho", 15),
        ("10 min me band kar dena", 10),
    ],
)
def test_the_time_friends_have_is_not_a_delivery_time(query: str, minutes: int):
    out = read_limits(query)
    assert (out.max_eta, out.open_for) == (None, minutes)


@pytest.mark.parametrize(
    ("query", "eta"),
    [
        ("a place that is open and delivers in 30 minutes", 30),
        ("open places within 25 min", 25),
        ("dosa in 20 minutes", 20),
        ("30 min tak aa jaye", 30),
        ("give me a dosa in 20 minutes", 20),
        ("add a coke, deliver within 40 minutes", 40),
        ("biryani for 4 in 45 minutes", 45),
    ],
)
def test_a_delivery_time_is_still_one(query: str, eta: int):
    out = read_limits(query)
    assert (out.max_eta, out.open_for) == (eta, None)


def test_both_times_in_one_message():
    out = read_limits("let them add dishes for 10 minutes, and it must arrive within 45 minutes")
    assert (out.max_eta, out.open_for) == (45, 10)
