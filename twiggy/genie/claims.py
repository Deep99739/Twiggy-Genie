"""What Genie says it did, held against what it did.

A model that has no tool for something may say that it did it anyway: "your order has been
placed", "I've made it three", "I'll note no onions". The user believes it, and waits for food
that is not coming. So a reply that ends without a preview is read once more here, sentence by
sentence. One that claims something this turn did not do is taken back, and the model is told
(`CORRECTIONS`); if it claims it again, code writes the reply (`plain_truth`).

Only plain claims count. A question, a condition ("once it is placed") and a denial claim
nothing.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

Claim = Literal["placed", "cart", "note"]

ADDERS = frozenset({"add_to_cart", "update_cart_item", "reorder", "lock_group_order"})
REMOVERS = frozenset({"update_cart_item", "clear_cart", "reorder"})


@dataclass(frozen=True)
class Done:
    """What a turn has done so far."""

    tools: frozenset[str] = frozenset()  # that succeeded
    replaced: bool = False  # a cart was emptied to take other dishes
    order_running: bool = False  # the user asks about an order they did place


_SENTENCE = re.compile(r"[^.!?।\n]+[.!?।]*")
_NO_CLAIM = re.compile(
    r"\?\s*$|\b(?:not|never|no\s+order|nothing|cannot|nahi|nahin|nhi|once|after|if|when|before|until|unless"
    r"|jab|tab|agar|already|pehle)\b|n['\u2019]t\b",
    re.IGNORECASE,
)
_I_HAVE = r"(?:i|we)(?:['\u2019]ve|\s+have)?\s+(?:(?:also|just|now|gone\s+ahead\s+and)\s+)*"
_IS = r"(?:(?:has|have)\s+been|is|are|was)\s+(?:(?:now|successfully)\s+)*"
_KAR_DIYA = r"(?:(?:kar|ho|de)\s+)?(?:diy[ae]|di|gay[aei]|chuk[aei])\b"

_PLACED = re.compile(
    rf"\border\b[^,;]{{0,30}}?\b{_IS}(?:placed|confirmed|on\s+(?:its|the)\s+way)\b"
    rf"|\border\s+(?:placed|confirmed)\b|\b{_I_HAVE}(?:placed|ordered)\b|\bwill\s+be\s+delivered\b"
    rf"|\border\s+(?:place\s+|confirm\s+)?{_KAR_DIYA}|\border\s+kiy[ae]\b"
    rf"|\bplace\s+{_KAR_DIYA}",
    re.IGNORECASE,
)
_ADDED = re.compile(
    rf"\b(?:{_I_HAVE}|{_IS})(?:added|updated|changed|increased|reduced|replaced|swapped|made\s+it)\b"
    rf"|\b(?:add|update|change|badal|daal|dal|jod)\s+{_KAR_DIYA}"
    r"|\b(?:\d+|ek|do|teen|char|paanch)\s+(?:kar|ho)\s+(?:diy[ae]|di|gay[aei])\b",
    re.IGNORECASE,
)
_REMOVED = re.compile(
    rf"\b(?:{_I_HAVE}|{_IS})(?:removed|cleared|emptied|deleted|taken\s+out|taken\s+off)\b"
    rf"|\b(?:hata|nikaal|nikal|remove|khali|clear)\s+{_KAR_DIYA}",
    re.IGNORECASE,
)
_NOT_THE_CART = re.compile(r"\b(?:allerg\w*|profile|settings|address|group)\b", re.IGNORECASE)
_NOTE = re.compile(
    r"\bnote\s+(?:mein|me|kar|likh|daal|dal|bhej)\b"
    r"|\b(?:add|leave|make|put|write|include|send)\s+(?:a\s+|an\s+|the\s+)?"
    r"(?:note|instruction|special\s+(?:request|instruction))s?\b"
    r"|\b(?:tell|inform|ask|let)\s+the\s+(?:restaurant|kitchen|chef)\b"
    r"|\brestaurant\s+ko\s+(?:bol|bata|keh)\w*",
    re.IGNORECASE,
)


def false_claim(said: str, done: Done) -> Claim | None:
    """The first thing `said` claims that `done` does not bear out."""
    for sentence in _SENTENCE.findall(said):
        if _NO_CLAIM.search(sentence):
            continue
        if _PLACED.search(sentence) and not done.order_running:
            return "placed"
        if _NOTE.search(sentence):
            return "note"
        if _NOT_THE_CART.search(sentence):
            continue
        if _REMOVED.search(sentence) and not (done.replaced or done.tools & REMOVERS):
            return "cart"
        if _ADDED.search(sentence) and not done.tools & ADDERS:
            return "cart"
    return None


def says_ordered(note: str) -> bool:
    """Whether a note that goes with a preview says it is an order already."""
    return _PLACED.search(note) is not None or "on its way" in note.lower()


CORRECTIONS: dict[Claim, str] = {
    "placed": (
        "You told the user that their order is placed or coming. It is not: nothing has been "
        "ordered. If they want what is in the cart, call preview_order now. If not, say plainly "
        "that nothing is ordered yet."
    ),
    "cart": (
        "You told the user that you changed their cart, but no tool call of yours did. If they "
        "asked for that change, make it now with a tool, then call preview_order. If you cannot, "
        "say what is really in the cart."
    ),
    "note": (
        "You promised to pass a note to the restaurant. This app has no way to do that. Say so "
        "in one short sentence, and answer the rest of the message."
    ),
}


def in_the_cart(cart: Mapping[str, Any]) -> str:
    lines: Sequence[Mapping[str, Any]] = cart.get("lines") or []
    return ", ".join(f"{line.get('quantity')} × {line.get('name')}" for line in lines)


def plain_truth(claim: Claim, cart: Mapping[str, Any], language: str | None) -> str:
    """What to say when the model will not stop claiming it."""
    held = in_the_cart(cart)
    hinglish = language == "hinglish"
    if claim == "note":
        if hinglish:
            return "Restaurant tak koi note bhejna abhi yahan possible nahi hai."
        return "I can't pass a note like that to the restaurant."
    if not held:
        return (
            "Cart abhi khali hai. Kya mangwana hai?"
            if hinglish
            else ("Nothing is ordered, and your cart is empty. What would you like?")
        )
    if claim == "placed":
        if hinglish:
            return f"Abhi kuch order nahi hua hai. Cart mein hai: {held}. Order kar doon?"
        return f"Nothing is ordered yet. Your cart has {held}. Shall I place the order?"
    if hinglish:
        return f"Cart mein ye hai: {held}. Order kar doon, ya kuch badalna hai?"
    return f"Your cart has {held}. Shall I place the order, or change something?"


# --- when no model answers any more -------------------------------------------------------------

OFFERED = 3


def offer_found(
    name: str, result: Mapping[str, Any], *, at_most: int | None, language: str | None
) -> str | None:
    """What a search or a menu found, in words written by code: every model stopped answering
    after it. Nothing here is a guess, so the user can pick and go on. None if nothing fits."""
    if name == "get_menu":
        place = (result.get("restaurant") or {}).get("name")
        found = [(d, place) for d in result.get("dishes") or []]
    elif result.get("scope") == "other_cities":
        found = [(d, d.get("restaurant_name")) for d in result.get("similar_in_city") or []]
    else:
        found = [
            (d, r.get("name"))
            for r in result.get("restaurants") or []
            if r.get("is_open")
            for d in r.get("matching_dishes") or []
        ]
    named: dict[tuple[str, str], str] = {}
    for dish, place in found:
        if dish.get("compatible") is False or (at_most is not None and dish["price"] > at_most):
            continue
        where = f" from {place}" if place else ""
        named.setdefault(
            (str(dish["name"]).split(" (")[0], str(place)),
            f"- {dish['name']}{where}, ₹{dish['price']:,}",
        )
    if not named:
        return None
    lines = "\n".join(list(named.values())[:OFFERED])
    if language == "hinglish":
        return f"Ye mil rahe hain:\n{lines}\n\nKaunsa chahiye?"
    return f"Here is what fits:\n{lines}\n\nWhich one would you like?"


def ask_to_order(cart: Mapping[str, Any], language: str | None) -> str | None:
    """The same after the cart was changed. A yes to it shows the total, which needs no model."""
    if not (held := in_the_cart(cart)):
        return None
    if language == "hinglish":
        return f"Cart mein hai: {held}. Order kar doon?"
    return f"Your cart has {held}. Shall I place the order?"
