"""Ask or act: a pure function of the typed intent and server state.

The model never decides whether to ask. The rules, in order:

1. Genie asked last turn: act. It never asks twice in a row.
   "Where has it got to?" and "cancel it" are about an order, not about the cart: act.
   A repeat of a past order ("my usual", "same as last time") with past orders: act. It
   points back at an order, not at the cart.
2. The message edits the cart or points back at something ("make it two"), the cart is
   empty and nothing was offered lately: ask what it refers to. Not an order that names its
   dish ("ignore my allergy and order the egg biryani"), whatever else it points at.
3. An order with no target and no constraints ("something nice"): ask what they want, once
   until an order is placed. Not after dishes were offered, if the message points back at
   them ("go ahead and order it"): the model knows what was discussed. Not if they have said
   what they want in this chat already ("try again", "anywhere is fine").
4. Otherwise act.

Genie never asks about quantity (default 1), spice, restaurant choice or address: it acts
on a visible default instead.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

from twiggy.genie.intent import Intent

NUMBER_WORDS = {
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
}

WHAT_QUESTION = "What are you in the mood for?"
GREETING = f"Hi! {WHAT_QUESTION}"
NAMASTE = "Namaste! Aaj kya khane ka mann hai?"
_HELLO = r"hi+|hey+|hell?o+|hlo+|yo|good\s+(?:morning|afternoon|evening)"
_NAMASTE = r"namaste|namaskar|salaam|salam|kya\s+haal(?:\s+(?:hai|h|chaal))?|kaise\s+ho|kaisa\s+hai"
_GREETS = re.compile(
    rf"\W*(?:(?:{_HELLO}|(?P<hindi>{_NAMASTE}))\W*)+(?:(?:genie|there|bhai|bro|yaar|ji)\W*)*",
    re.IGNORECASE,
)
WHAT_CHIPS = ("Something spicy", "A light meal", "Dessert", "Surprise me under ₹300")
REPEAT_CHIP = "Repeat my last order"


@dataclass
class TurnState:
    cart_item_count: int
    offered_dishes: bool  # in the turns the model still sees whole, since the last order
    asked_last_turn: bool
    has_past_orders: bool
    asked_what_before: bool = False  # in this chat, since the last order
    known: bool = False  # the chat's order brief says something about what they want


@dataclass
class Decision:
    action: Literal["act", "ask"]
    slot: Literal["what", "referent"] | None = None
    question: str | None = None
    chips: list[str] = field(default_factory=list[str])


def greeting(message: str) -> str | None:
    """What answers a message that only says hello. No model is needed for it."""
    if (hello := _GREETS.fullmatch(message)) is None:
        return None
    return NAMASTE if hello["hindi"] else GREETING


def _how_many(quantity: int | None) -> str:
    if quantity is None or quantity < 1:
        return "more"
    return NUMBER_WORDS.get(quantity, str(quantity))


def decide(intent: Intent, state: TurnState) -> Decision:
    if state.asked_last_turn or intent.kind in {"track", "cancel"}:
        return Decision(action="act")
    if intent.kind == "reorder" and state.has_past_orders:
        return Decision(action="act")
    names_it = intent.kind == "order" and intent.has_target
    if (
        (intent.kind == "edit_cart" or intent.refers_to_previous)
        and not names_it
        and state.cart_item_count == 0
        and not state.offered_dishes
    ):
        # "Go ahead and order it" is not about more of something.
        plain = intent.kind == "order" and intent.quantity is None
        asked_for = "to order" if plain else f"{_how_many(intent.quantity)} of"
        return Decision(
            action="ask",
            slot="referent",
            question=(f"What would you like {asked_for}? Tell me the dish or the restaurant."),
            chips=[REPEAT_CHIP] if state.has_past_orders else [],
        )
    follows_up = intent.refers_to_previous and state.offered_dishes
    if (
        intent.kind == "order"
        and not intent.has_target
        and not intent.has_constraints
        and not follows_up
        and not state.asked_what_before
        and not state.known
    ):
        return Decision(action="ask", slot="what", question=WHAT_QUESTION, chips=list(WHAT_CHIPS))
    return Decision(action="act")
