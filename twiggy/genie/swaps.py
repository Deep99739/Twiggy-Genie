"""Say so when the order on screen is not what the user asked for.

The rules tell the model to explain a replacement, and the backup models often leave it out:
"egg fried rice" got "Your total is ₹286" under a Schezwan rice. The search result shows that
the dish was missing or ruled out, so the explanation does not have to depend on the model.
"""

import re
from collections.abc import Sequence
from typing import Any

MAX_NAME = 60

# Words of a reply that does explain it, in English or Hinglish.
_EXPLAINED = re.compile(
    r"instead|available|could(?:n['’]t| not)|can(?:['’]t|not)|not found|unfortunately|sorry"
    r"|contain|conflict|allerg|closest|\bnahi",
    re.IGNORECASE,
)


def _asked_for(args: dict[str, Any]) -> str:
    for key in ("query", "cuisine"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            name = " ".join(value.split())
            return f"“{name[:MAX_NAME].rstrip()}”"
    return "what you asked for"


def swap_note(events: Sequence[dict[str, Any]], *, city: str) -> str | None:
    """The sentence a turn still owes the user, or None.

    Only the turn's first search counts: it is for what the user asked, and any later one
    looks for a replacement.
    """
    if not any(e["type"] == "preview" for e in events):
        return None
    if _EXPLAINED.search("".join(e["delta"] for e in events if e["type"] == "text")):
        return None
    start = next(
        (e for e in events if e["type"] == "tool_start" and e["name"].startswith("search_")), None
    )
    if start is None:
        return None
    end = next((e for e in events if e["type"] == "tool_end" and e["id"] == start["id"]), None)
    result = end.get("result") if end is not None else None
    messages = result.get("messages") if isinstance(result, dict) else None
    codes = {m.get("code") for m in messages or [] if isinstance(m, dict)}
    asked = _asked_for(start["input"])
    if "all_matches_blocked" in codes:
        # It does not say that this one is safe: the card carries what could not be checked.
        return f"Nothing for {asked} fits your diet and allergies, so I picked something else."
    if "no_match_in_city" in codes:
        return f"I couldn't find {asked} in {city}, so this is the closest match."
    return None
