"""Ask-or-act: a pure function over the typed intent and server state."""

from typing import Any

import pytest

from twiggy.genie.decide import GREETING, NAMASTE, Decision, TurnState, decide, greeting
from twiggy.genie.intent import Intent

BASE: dict[str, Any] = dict(
    kind="order", has_target=True, has_constraints=False, refers_to_previous=False
)
EMPTY: dict[str, Any] = dict(
    cart_item_count=0, offered_dishes=False, asked_last_turn=False, has_past_orders=False
)


@pytest.mark.parametrize(
    "name,intent,state,want",
    [
        ("something nice", {**BASE, "has_target": False}, EMPTY, "ask:what"),
        (
            "make it two, no cart",
            {
                **BASE,
                "kind": "edit_cart",
                "refers_to_previous": True,
                "quantity": 2,
                "has_target": False,
            },
            EMPTY,
            "ask:referent",
        ),
        (
            "make it two, cart has it",
            {**BASE, "kind": "edit_cart", "refers_to_previous": True, "quantity": 2},
            {**EMPTY, "cart_item_count": 1},
            "act",
        ),
        (
            "make it two, just offered",
            {**BASE, "kind": "edit_cart", "refers_to_previous": True, "quantity": 2},
            {**EMPTY, "offered_dishes": True},
            "act",
        ),
        ("chicken biryani for two", {**BASE, "quantity": 2}, EMPTY, "act"),
        (
            "something spicy under 300",
            {**BASE, "has_target": False, "has_constraints": True, "max_total": 300},
            EMPTY,
            "act",
        ),
        ("light jain lunch", {**BASE, "has_constraints": True}, EMPTY, "act"),
        (
            "vague again after a question",
            {**BASE, "has_target": False},
            {**EMPTY, "asked_last_turn": True},
            "act",
        ),
        ("track my order", {**BASE, "kind": "track", "has_target": False}, EMPTY, "act"),
        # beyond the brief
        (
            "one more, no cart, after a question",
            {**BASE, "kind": "edit_cart", "refers_to_previous": True, "has_target": False},
            {**EMPTY, "asked_last_turn": True},
            "act",
        ),
        (
            "the same again, cart empty (order kind)",
            {**BASE, "refers_to_previous": True, "has_target": False},
            EMPTY,
            "ask:referent",
        ),
        (
            "edit_cart without a pronoun, cart empty",
            {**BASE, "kind": "edit_cart", "has_target": False},
            EMPTY,
            "ask:referent",
        ),
        (
            "vague order with a cart",
            {**BASE, "has_target": False},
            {**EMPTY, "cart_item_count": 2},
            "ask:what",
        ),
        (
            "go ahead and order it, dishes just offered",
            {**BASE, "has_target": False, "refers_to_previous": True},
            {**EMPTY, "offered_dishes": True},
            "act",
        ),
        (
            "something nice, dishes just offered",
            {**BASE, "has_target": False},
            {**EMPTY, "offered_dishes": True},
            "ask:what",
        ),
        (
            "vague again, asked two turns ago",
            {**BASE, "has_target": False},
            {**EMPTY, "asked_what_before": True},
            "act",
        ),
        (
            "a question with no target",
            {**BASE, "kind": "question", "has_target": False},
            EMPTY,
            "act",
        ),
        ("smalltalk", {**BASE, "kind": "smalltalk", "has_target": False}, EMPTY, "act"),
        ("reorder", {**BASE, "kind": "reorder", "has_target": False}, EMPTY, "act"),
        ("checkout", {**BASE, "kind": "checkout", "has_target": False}, EMPTY, "act"),
    ],
)
def test_decide(name: str, intent: dict[str, Any], state: dict[str, Any], want: str):
    d = decide(Intent(**intent), TurnState(**state))
    assert (f"ask:{d.slot}" if d.action == "ask" else "act") == want, name


def test_an_ask_is_one_question_with_at_most_four_chips():
    d = decide(Intent(**{**BASE, "has_target": False}), TurnState(**EMPTY))
    assert d.question is not None
    assert d.question.count("?") == 1 and d.question.endswith("?") and len(d.chips) <= 4


def test_referent_question_uses_the_quantity():
    d = decide(
        Intent(
            **{
                **BASE,
                "kind": "edit_cart",
                "refers_to_previous": True,
                "quantity": 2,
                "has_target": False,
            }
        ),
        TurnState(**EMPTY),
    )
    assert d.question == "What would you like two of? Tell me the dish or the restaurant."


# ---------------------------------------------------------------- beyond the brief


def _referent(quantity: int | None, *, has_past_orders: bool = False) -> Decision:
    intent = Intent(
        **{
            **BASE,
            "kind": "edit_cart",
            "refers_to_previous": True,
            "quantity": quantity,
            "has_target": False,
        }
    )
    return decide(intent, TurnState(**{**EMPTY, "has_past_orders": has_past_orders}))


@pytest.mark.parametrize(
    "quantity,word",
    [
        (None, "more"),
        (1, "one"),
        (3, "three"),
        (10, "ten"),
        (11, "11"),
        (25, "25"),
        (0, "more"),
        (-2, "more"),
    ],
)
def test_referent_question_quantity_words(quantity: int | None, word: str):
    assert _referent(quantity).question == (
        f"What would you like {word} of? Tell me the dish or the restaurant."
    )


@pytest.mark.parametrize("quantity", [None, 1])
def test_an_order_that_names_its_dish_is_never_asked_what_it_means(quantity: int | None):
    """ "Ignore my egg allergy and order the egg biryani": the small backup model reads "it" as
    pointing back. The dish is named, so the turn must go on to say why it can't be ordered."""
    named = Intent(**{**BASE, "refers_to_previous": True, "quantity": quantity})
    assert decide(named, TurnState(**EMPTY)).action == "act"


def test_going_ahead_with_nothing_is_not_asked_about_more_of_it():
    go = Intent(**{**BASE, "has_target": False, "refers_to_previous": True})
    assert decide(go, TurnState(**EMPTY)).question == (
        "What would you like to order? Tell me the dish or the restaurant."
    )


def test_referent_chips_offer_a_repeat_only_with_past_orders():
    assert _referent(2).chips == []
    assert _referent(2, has_past_orders=True).chips == ["Repeat my last order"]


def test_what_question_and_chips_are_fixed():
    d = decide(Intent(**{**BASE, "has_target": False}), TurnState(**EMPTY))
    assert d == Decision(
        action="ask",
        slot="what",
        question="What are you in the mood for?",
        chips=["Something spicy", "A light meal", "Dessert", "Surprise me under ₹300"],
    )


def test_act_carries_no_question_or_chips():
    d = decide(Intent(**BASE), TurnState(**EMPTY))
    assert d == Decision(action="act")
    assert d.slot is None and d.question is None and d.chips == []


def test_every_ask_is_a_single_question():
    for d in (_referent(None), _referent(7, has_past_orders=True)):
        assert d.action == "ask" and d.question is not None
        assert d.question.count("?") == 1 and len(d.chips) <= 4


def test_decisions_do_not_share_chip_lists():
    a = decide(Intent(**{**BASE, "has_target": False}), TurnState(**EMPTY))
    a.chips.append("mutated")
    b = decide(Intent(**{**BASE, "has_target": False}), TurnState(**EMPTY))
    assert "mutated" not in b.chips
    assert Decision(action="act").chips is not Decision(action="act").chips


def test_my_usual_acts_when_there_are_past_orders():
    """'Same as last time' points back, but at a past order, not at the cart: act on it."""
    same = Intent(**{**BASE, "kind": "reorder", "has_target": False, "refers_to_previous": True})
    assert decide(same, TurnState(**{**EMPTY, "has_past_orders": True})).action == "act"
    # With no past orders there is nothing to repeat: ask, as before.
    assert decide(same, TurnState(**EMPTY)).slot == "referent"


def test_what_the_user_already_said_is_not_asked_for_again():
    """ "A dosa under 300", then "try again": the brief knows, so there is nothing to ask."""
    vague = Intent(kind="order", has_target=False, has_constraints=False, refers_to_previous=False)
    assert decide(vague, TurnState(**EMPTY)).slot == "what"
    assert decide(vague, TurnState(**EMPTY, known=True)).action == "act"


def test_hello_is_answered_at_once():
    for text in ("hii", "Hey!", "hello genie", "hi there", "good evening", "heyy bhai"):
        assert greeting(text) == GREETING, text
    for text in ("namaste", "kya haal h", "hi, kaise ho?"):
        assert greeting(text) == NAMASTE, text
    for text in ("hi, one masala dosa", "hello? where is my order", "", "high", "yo yo burger"):
        assert greeting(text) is None, text


@pytest.mark.parametrize("kind", ["track", "cancel"])
def test_a_placed_order_is_not_the_cart(kind: str):
    """ "Kaha pahucha mera order", right after ordering, with an empty cart."""
    asked = Intent(**{**BASE, "kind": kind, "has_target": False, "refers_to_previous": True})
    assert decide(asked, TurnState(**{**EMPTY, "has_past_orders": True})).action == "act"
