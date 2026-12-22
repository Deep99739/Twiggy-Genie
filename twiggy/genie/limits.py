"""The price limit a user stated earlier in a chat, for the turns that come after.

"A dessert under 150", then "you choose": the model reads the second message on its own and
orders something for ₹399. The prompt's rule about it is easy to miss, so the turn finds the
limit here and says it again in the note for that turn (`limit_hint`).

A number counts as a limit only when both sides agree on it: the user wrote it, and the model
passed it to a tool as `max_price` or `max_total` in that same turn. So "2 dosas" is never one,
and neither is a budget from the profile. An order ends it: the next request starts afresh.

The other way round, `without_profile_limit` drops the profile's budget where the model passes
it as this order's limit. The server checks that budget itself, and asks for a second yes.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

LIMIT_ARGUMENTS = ("max_total", "max_price")
_NUMBER = re.compile(r"\d[\d,]*")


def _numbers(text: str) -> set[int]:
    return {int(found.replace(",", "")) for found in _NUMBER.findall(text)}


def stated_limit(turns: Iterable[tuple[str, Sequence[Mapping[str, Any]]]]) -> int | None:
    """The newest limit in `turns` (each a user's message and its stored parts, newest first)."""
    for user_text, parts in turns:
        if any(part.get("type") == "order" for part in parts):
            return None
        written = _numbers(user_text)
        for part in reversed(parts):
            if part.get("type") != "tool_start":
                continue
            given = part.get("input") or {}
            for name in LIMIT_ARGUMENTS:
                value = given.get(name)
                if isinstance(value, int) and not isinstance(value, bool) and value in written:
                    return value
    return None


def limit_hint(limit: int | None) -> str | None:
    if limit is None:
        return None
    return (
        f"Earlier in this chat the user set a price limit of ₹{limit:,}. It still holds, even "
        f'after "you choose" or "anything", unless this message changes it: pass max_price '
        f"{limit} in every search. If nothing fits, add nothing: say so, name one dish just "
        "above the limit with its price, and ask if they want it instead."
    )


def without_profile_limit(
    given: Mapping[str, Any], *, budget: int | None, said: Iterable[str], read: int | None = None
) -> dict[str, Any]:
    """A tool's arguments, less a `max_total` that is only the profile's `budget`: not a number
    in what the user `said` in this chat, nor the limit `read` from this message ("four
    hundred")."""
    args = dict(given)
    limit = args.get("max_total")
    if limit is None or limit != budget or limit == read:
        return args
    if not any(limit in _numbers(text) for text in said):
        del args["max_total"]
    return args
