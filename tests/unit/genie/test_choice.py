"""When Genie may put a dish in the cart: only when the user said which."""

import json
from pathlib import Path
from typing import Any

import pytest

from twiggy.core.catalog import read_request
from twiggy.db.models import Restaurant
from twiggy.genie.choice import (
    AN_AI,
    EACH_PART,
    NO_DRINKS,
    NO_MONEY,
    NO_NOTES,
    NO_SUPPORT,
    SOME_VEG,
    THEIR_DISH,
    adds_more,
    asks_what,
    leaves_the_pick,
    may_add,
    may_lock,
    may_replace,
    reminders,
    turns_down_an_offer,
)
from twiggy.genie.intent import FALLBACK_INTENT, Intent

DATASET = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"
RESTAURANTS = [
    Restaurant(id=r["id"], name=r["name"])
    for r in json.loads((DATASET / "restaurants.json").read_text("utf-8"))
]
NAMES = {d["name"] for d in json.loads((DATASET / "dishes.json").read_text("utf-8"))}


def adds(text: str, kind: str = "order", refers: bool = False, **more: Any) -> bool:
    intent = Intent.model_validate(
        {"kind": kind, "has_target": True, "has_constraints": False, "refers_to_previous": refers}
    )
    return may_add(text, intent, read_request(text, RESTAURANTS), names=NAMES, **more)


@pytest.mark.parametrize(
    "text",
    [
        "one masala dosa",
        "a dosa under 300",
        "chicken biryani for two",
        "order 10 paneer biryanis for the office",
        "egg fried rice please",
        "ek butter chicken mangwa do",
        "2 masala dosas and 1 medu vada",
        "a rogan josh from Tadka Cafe 73, not too spicy",
        "an extra crispy masala dosa bhai",
    ],
)
def test_a_dish_that_is_named_is_asked_for(text: str):
    assert adds(text)


@pytest.mark.parametrize(
    "text",
    [
        "kuch chatpata khaane ka man hai",
        "kuch chatpata batao dinner ke liye",
        "order something spicy under 300 that arrives in 30 minutes, no peanuts",
        "a dessert under 150",
        "chinese food, I am allergic to soy",
        "a vegetarian dinner without dairy under 350",
        "get me a light jain lunch",
        "something with paneer",
        "biryani",
        "a curry please",
        "something healthy from Biryani Corner 118",
        "I am hungry",
        "a burger",
    ],
)
def test_a_mood_or_a_choice_of_many_is_not(text: str):
    assert not adds(text)
    assert not adds(text, "question")


@pytest.mark.parametrize(
    "text",
    [
        "surprise me under 300",
        "You choose. Anything that fits my profile.",
        "something spicy, you decide",
        "order from Spice House 7, whatever they recommend",
        "aap hi decide karo",
    ],
)
def test_the_choice_may_be_left_to_genie(text: str):
    assert adds(text)


@pytest.mark.parametrize(
    "text",
    ["yes", "go ahead and order it", "the first one", "add that", "pehla wala", "ok mangwa do"],
)
def test_a_pick_counts_once_something_was_offered(text: str):
    assert adds(text, offered=True) and adds(text, asked=True)
    assert not adds(text)


@pytest.mark.parametrize(
    "text", ["no, something else", "kuch aur batao", "something spicier", "any other options?"]
)
def test_asking_for_more_is_not_a_pick(text: str):
    assert not adds(text, offered=True, asked=True)


def test_what_is_in_the_cart_may_always_be_changed():
    assert adds("make it two", "edit_cart", refers=True, in_cart=True)
    assert adds("swap the paneer for something less spicy", "edit_cart", in_cart=True)
    assert adds("my usual", "reorder")


def test_a_question_about_a_dish_orders_nothing():
    assert not adds("is the pav bhaji spicy?", "question")
    # No model could label it: the words decide.
    text = "order a masala dosa"
    assert may_add(text, FALLBACK_INTENT, read_request(text), names=NAMES)


def test_a_dish_named_earlier_still_stands():
    assert adds("try again", wanted=["masala", "dosa"])
    assert adds("anywhere is fine", wanted=["masala", "dosa"])
    assert not adds("try again", wanted=["dessert"])
    assert not adds("a dessert instead", wanted=["masala", "dosa"])


@pytest.mark.parametrize(
    "text", ["my usual please", "same as last time", "repeat my last order", "pichla order phir se"]
)
def test_an_order_they_made_before_is_asked_for(text: str):
    assert adds(text)  # even if the intent model calls it an order


@pytest.mark.parametrize(
    "text",
    ["lock the group order", "everyone's in", "close it, we are done", "finish the group order"],
)
def test_a_group_order_is_closed_when_the_user_says_so(text: str):
    assert may_lock(text, asked=False)


def test_a_group_order_is_not_closed_by_a_mood():
    for text in (
        "kuch chatpata khaane ka man hai",
        "who has added what?",
        "yes",
        "don't lock it yet",
        "is everyone done?",
        "wait, do not close the group order",
        "abhi band mat karo",
        "what is the final price of the dosa",
    ):
        assert not may_lock(text, asked=False)
    assert may_lock("yes", asked=True) and not may_lock("no, not yet", asked=True)
    assert may_lock("can you close the group order?", asked=False)


@pytest.mark.parametrize(
    "text",
    [
        "don't add it",
        "do not order that one",
        "I don't want you to choose",
        "wait, that one is dear",
    ],
)
def test_a_refusal_is_not_a_pick(text: str):
    assert not adds(text, offered=True, asked=True)


def test_a_go_ahead_after_suggestions_is_not_asked_about_again():
    """Seen with a real model: "which of the three?", three times over."""
    for text in ("Go ahead and order it.", "yes", "ok kar do", "the first one"):
        assert leaves_the_pick(text, offered=True, asked=False), text
        assert not leaves_the_pick(text, offered=False, asked=False), text
    assert leaves_the_pick("you choose", offered=False, asked=False)
    for text in ("no, something else", "don't add it", "kuch chatpata khaane ka man hai"):
        assert not leaves_the_pick(text, offered=True, asked=True), text


def test_more_of_a_dish_that_is_in_the_cart():
    roll = "Chicken Kathi Roll (Regular)"
    for text in (
        "one more",
        "ek aur roll",
        "add 2 rolls more",
        "aur ek dal do",
        "add a chicken roll",
    ):
        assert adds_more(text, roll), text
    for text in (
        "haan kr do",
        "yes order it all",
        "haan bhel puri bhi add krdo aur order krdo sab",
    ):
        assert not adds_more(text, roll), text


def test_reminders_go_only_where_they_are_needed():
    for text in ("roll me pyaaz mt dalwana", "no onions please", "extra cheese on it"):
        assert reminders(text) == NO_NOTES, text
    for text in ("mummy k liye kuch veg", "something mild for my son"):
        assert reminders(text) == THEIR_DISH, text
    for text in ("sath me kuch thnda pine ko bhi chahiye", "add a coke", "any cold drinks?"):
        assert reminders(text) == NO_DRINKS, text
    for text in ("butter chicken", "kuch khane ke liye", "a dosa for my lunch", "mere liye roll"):
        assert reminders(text) is None, text


def test_nothing_on_any_menu_is_a_drink():
    """`NO_DRINKS` says so to the model. Should a menu ever have one, this fails."""
    dataset = Path(__file__).resolve().parents[3] / "twiggy_genie_v1_Dataset"
    dishes = json.loads((dataset / "dishes.json").read_text("utf-8"))
    assert dishes and not [d["name"] for d in dishes if reminders(d["name"]) == NO_DRINKS]


def test_an_open_request_adds_nothing_whatever_it_starts_with():
    """Each put something in a real cart unasked."""
    for text in (
        "ok sorry. paneer wala kuch 200 me",
        "ok something sweet then",
        "yes some paneer thing",
    ):
        assert not adds(text, offered=True, asked=True, in_cart=True), text
    assert not adds("and add raita", "edit_cart", in_cart=True)
    assert not adds("nhi yaar ye mehnga h", offered=True, asked=True, wanted=["dal", "makhani"])
    assert not adds("ye wala", wanted=["paneer", "wala", "kuch"])
    assert not adds("hmm not indian", "edit_cart", offered=True, asked=True)
    assert not adds("actually make it 3 and add smth sweet", "edit_cart", in_cart=True)
    for text in ("ok kuch bhi de do", "any of them", "acha chal wo paneer wala hi de de"):
        assert adds(text, offered=True, asked=True), text


def test_the_cart_goes_only_when_the_user_lets_it():
    asks = "Your cart has 2 dosas from Chaat Hub 1. Replace it with the Butter Chicken?"
    assert may_replace("yes", asked=asks) and may_replace("haan kr do", asked=asks)
    assert not may_replace("no, keep it", asked=asks)
    assert not may_replace("yes", asked="Butter Chicken is ₹184. Shall I add it?")
    too = "Cart mein 2 paneer hai. Kya Biryani Express 31 se gulab jamun add kar doon?"
    assert not may_replace("👍", asked=too) and not may_replace("haan", asked=too)
    gone = "Cart mein pehle se items hain. Kya unhe hata kar ye dosa add kar doon?"
    assert may_replace("👍", asked=gone)
    for text in (
        "butter chicken instead",
        "no wait remove the rolls",
        "sab hta de",
        "nahi ye hta do",
    ):
        assert may_replace(text, asked=""), text
    kept = ("don't remove the rolls", "cart mat hatana", "do not clear my cart", "hatana mat")
    for text in ("one butter chicken", "something cheaper", *kept):
        assert not may_replace(text, asked="") and not may_replace(text, asked=asks), text


def test_reminders_about_who_genie_is_and_what_it_cannot_do():
    assert reminders("abe tu bot hai kya") == AN_AI
    for text in ("kal ka order ka refund chahiye", "manager se baat kra"):
        assert reminders(text) == NO_SUPPORT, text
    assert reminders("dinner for 4, two of us are veg") == SOME_VEG
    assert reminders("wait one of em is jain") == SOME_VEG
    for text in ("can i pay cash", "how do i get a discount code", "koi offer hai kya"):
        assert reminders(text) == NO_MONEY, text
    assert reminders("two veg biryanis") is None
    assert reminders("2 kar do aur ek gulab jamun") == EACH_PART


def test_never_mind_is_about_the_offer_not_the_cart():
    asks = "Shall I replace your cart with Paneer Butter Masala from Chaat House 49?"
    for text in ("nvm remove it hes not hungry", "never mind", "rehne do", "forget it"):
        assert turns_down_an_offer(text, asked=asks) and not may_replace(text, asked=asks), text
    assert may_replace("nvm clear everything", asked=asks)
    assert may_replace("remove it", asked="") and not turns_down_an_offer("nvm", asked="")


def test_yes_to_what_would_you_like_picks_nothing():
    for text in ("yes", "ok", "haan", "👍"):
        assert not adds(text, offered=True, asked=True, asked_what=True), text
        assert adds(text, offered=True, asked=True), text
    assert adds("one masala dosa", asked=True, asked_what=True)
    assert adds("you choose", asked=True, asked_what=True)


def test_which_questions_leave_nothing_to_say_yes_to():
    for text in (
        "What would you like to order today?",
        "Ab kya khane ka mann hai?",
        "Kuch aur order karna hai kya?",
        "Anything else?",
    ):
        assert asks_what(text), text
    for text in (
        "Idli is ₹286 there. Add it to your cart?",
        "Which one would you like?",
        "Kya order kar doon?",
        "Replace it with the noodles?",
        "Inmein se kaunsa chahiye?",
    ):
        assert not asks_what(text), text
