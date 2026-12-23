"""Say so when the order on screen is not what the user asked for.

The rules tell the model to explain a replacement, and the backup models often leave it out:
"egg fried rice" got "Your total is ₹286" under a Schezwan rice. The search result shows that
the dish was missing or ruled out, so the explanation does not have to depend on the model.
"""

import re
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


def swap_note(
    first_search: tuple[dict[str, Any], dict[str, Any]] | None, said: str, *, city: str
) -> str | None:
    """The sentence that a preview still owes the user, or None.

    `first_search` is the turn's first search, its arguments and its result: it is for what the
    user asked, and any later one looks for a replacement. `said` is Genie's own words so far.
    """
    if first_search is None or _EXPLAINED.search(said):
        return None
    args, result = first_search
    codes = {m.get("code") for m in result.get("messages") or [] if isinstance(m, dict)}
    asked = _asked_for(args)
    if "all_matches_blocked" in codes:
        # It does not say that this one is safe: the card carries what could not be checked.
        return f"Nothing for {asked} fits your diet and allergies, so I picked something else."
    if "no_match_in_city" in codes:
        return f"I couldn't find {asked} in {city}, so this is the closest match."
    return None
