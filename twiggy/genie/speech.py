"""What Genie says aloud when the user ordered by voice.

`spoken_text(parts)` reads a turn's stored parts and returns one short, plain sentence or
two for the browser's speech synthesis. When the turn shows a card, the words come from
the server's own data in it, never from the model's wording:

- `order`: the restaurant the order was placed with;
- `preview`: the lines, total and ETA (`confirm`), or the total and the limit it is above
  (`confirm_again`), chosen by `budget_is_the_limit` as the text reply does;
- `clarify`: the question.

With no card, the turn's text is spoken, cut to MAX_SPOKEN_CHARS at a sentence end. A turn
that failed speaks a generic sentence. Tool results (`tool_end`, with any
`untrusted_content` or restaurant `about` text in them) and notices are never spoken.

Everything spoken passes `_plain`: markup tags and any character a speech engine could
read as markup (SSML, Markdown) are removed, so the result is plain text.
"""

import re
from collections.abc import Callable, Sequence
from typing import Any

from twiggy.core.constants import REASK_THRESHOLD_INR

MAX_SPOKEN_CHARS = 300
ERROR_SPEECH = "Sorry, something went wrong. Please try again."
NOTHING_TO_SAY = "Please check the screen."

_TAG = re.compile(r"<[^>]*>")
_RUPEES = re.compile(r"₹\s*([\d,]+(?:\.\d+)?)")
# Kept: letters and digits in any script, whitespace and plain punctuation. An apostrophe
# is kept only inside a word ("Domino's").
_NOT_PLAIN = re.compile(r"[^\w\s.,?!:;×'-]|_")
_LOOSE_APOSTROPHE = re.compile(r"(?<!\w)'|'(?!\w)")
_SPACES = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _plain(text: str) -> str:
    text = _TAG.sub(" ", text)
    text = _RUPEES.sub(r"\1 rupees", text)
    text = _NOT_PLAIN.sub(" ", text)
    text = _LOOSE_APOSTROPHE.sub(" ", text)
    return _SPACES.sub(" ", text).strip()


def _cut(text: str) -> str:
    """At most MAX_SPOKEN_CHARS, ending at a sentence end if there is one, else a word."""
    if len(text) <= MAX_SPOKEN_CHARS:
        return text
    head = text[:MAX_SPOKEN_CHARS]
    ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    if ends:
        return head[: ends[-1]].strip()
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).strip()


def _amount(value: Any) -> str:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("an amount must be an int")
    return f"{value:,}"


def budget_is_the_limit(reasons: Sequence[str], budget: int | None) -> bool:
    """Whether a second confirmation names the user's budget rather than ₹2,000: with both
    reasons, the lower limit is named, so the budget only if it is under ₹2,000 (or not
    known). Shared with `agent.over_limit_text`, so the spoken and written replies agree."""
    return "above_profile_budget" in reasons and (
        "above_2000" not in reasons or budget is None or budget < REASK_THRESHOLD_INR
    )


def _name(value: Any) -> str:
    name = _plain(value) if isinstance(value, str) else ""
    if not name:
        raise ValueError("a name must be a non-empty string")
    return name


def _preview(part: dict[str, Any]) -> str:
    data = part["preview"]["order_preview"]
    total = _amount(data["bill"]["total"])
    if part.get("stage") == "confirm_again":
        # The limit the server named at placement (stream.preview's `limit`), else the
        # reasons the preview card was shown with and no known budget.
        named = part.get("limit")
        named = named if isinstance(named, dict) else {}
        reasons = named.get("reasons")
        if not (isinstance(reasons, list) and all(isinstance(r, str) for r in reasons)):
            reasons = part["preview"].get("acknowledgment_reasons") or []
        budget = named.get("budget")
        budget = budget if isinstance(budget, int) and not isinstance(budget, bool) else None
        if budget_is_the_limit(reasons, budget):
            limit = f"your {_amount(budget)} rupees budget" if budget is not None else "your budget"
        else:
            limit = f"{_amount(REASK_THRESHOLD_INR)} rupees"
        return f"The total is {total} rupees, which is above {limit}. Say yes again to place it."
    lines = ", ".join(
        f"{_amount(line['quantity'])} × {_name(line['name'])}" for line in data["lines"]
    )
    if not lines:
        raise ValueError("a preview has lines")
    restaurant = _name(data["restaurant"]["name"])
    eta = _amount(data["eta_minutes"])
    return (
        f"{lines} from {restaurant}. Total {total} rupees, arriving in about {eta} minutes. "
        "Say yes to place the order."
    )


def _order(part: dict[str, Any]) -> str:
    restaurant = _name(part["order"]["restaurant"]["name"])
    return f"Order placed with {restaurant}. I'll tell you when it's on the way."


def _clarify(part: dict[str, Any]) -> str:
    return _cut(_name(part["question"]))


# Cards in order of precedence: a placed order, then the latest preview, then a question.
_CARDS: list[tuple[str, Callable[[dict[str, Any]], str]]] = [
    ("order", _order),
    ("preview", _preview),
    ("clarify", _clarify),
]


def spoken_text(parts: list[dict[str, Any]]) -> str:
    """The words to speak for a turn's stored parts (see the module docstring)."""
    if any(p.get("type") == "error" for p in parts):
        return ERROR_SPEECH
    for kind, speak in _CARDS:
        for part in reversed([p for p in parts if p.get("type") == kind]):
            try:
                return speak(part)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue  # malformed card data: try the next card, then the text
    said = "".join(
        p["text"] for p in parts if p.get("type") == "text" and isinstance(p.get("text"), str)
    )
    return _cut(_plain(said)) or NOTHING_TO_SAY
