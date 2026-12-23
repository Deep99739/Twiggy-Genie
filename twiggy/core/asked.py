"""What a user's assistant searched for, for checks when a dish is added or an order previewed.

"Dinner under 300 for my son, he is allergic to peanuts" often reaches the server as a search,
then a cart and a preview that no longer mention the limit or the peanuts. Neither is in the
saved profile, so nothing else would notice. The searches are already in the audit log, so the
cart and the preview can compare themselves with what was asked and say so.

These are warnings, not refusals: the limit may have been meant per dish, and the user may have
changed their mind. The saved profile, and a limit sent as `max_total`, are enforced elsewhere.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from twiggy.core.catalog import read_request
from twiggy.core.types import Ctx, Message
from twiggy.db.models import AuditEvent, Dish

LOOK_BACK = timedelta(minutes=30)
_MAX_EVENTS = 30
_SEARCHES = ("search_restaurants", "get_menu")


@dataclass(frozen=True)
class Asked:
    max_price: int | None = None  # from the latest search that had a limit
    avoid: frozenset[str] = frozenset()  # allergens left out of any of the searches


def _read(args: dict[str, Any]) -> Asked:
    stated, query = args.get("max_price"), args.get("query")
    request = read_request(query if isinstance(query, str) else None)
    limits = [stated if isinstance(stated, int) else None, request.limits.max_price]
    return Asked(
        max_price=min((n for n in limits if n is not None), default=None),
        avoid=frozenset(request.diet.exclude),
    )


async def what_was_asked(ctx: Ctx) -> Asked:
    """What the caller's searches asked for since their last order.

    Only for outside assistants: on our own pages the user acts, and Genie keeps its own
    record of what they said.
    """
    if ctx.via != "agent":
        return Asked()
    rows = await ctx.session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.user_id == ctx.user_id,
            AuditEvent.tool.in_((*_SEARCHES, "place_order")),
            AuditEvent.outcome == "ok",
            AuditEvent.at > ctx.now() - LOOK_BACK,
        )
        .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
        .limit(_MAX_EVENTS)
    )
    max_price: int | None = None
    avoid: frozenset[str] = frozenset()
    for event in rows:
        if event.tool == "place_order":
            break
        found = _read(dict((event.detail or {}).get("args") or {}))
        max_price = found.max_price if max_price is None else max_price
        avoid |= found.avoid
    return Asked(max_price, avoid)


def above_search_limit(asked: Asked, total: int) -> list[Message]:
    limit = asked.max_price
    if limit is None or total <= limit:
        return []
    return [
        Message(
            code="above_search_limit",
            severity="requires_buyer_review",
            content=f"The last search was limited to ₹{limit:,}, and this order comes to "
            f"₹{total:,}. If ₹{limit:,} was the user's limit for the whole order, change the cart "
            "and preview again before asking them to confirm. Otherwise tell them the total is "
            "above it.",
        )
    ]


def asked_to_avoid(asked: Asked, dishes: Iterable[Dish]) -> list[Message]:
    """One message for each dish with an allergen the user's searches left out."""
    return [
        Message(
            code="asked_to_avoid",
            severity="requires_buyer_review",
            content=f"{dish.name} contains {', '.join(a.replace('_', ' ') for a in found)}, "
            "which the user's search asked to leave out. Replace it with a dish that does not, "
            "unless they have since said it is fine.",
        )
        for dish in dishes
        if (found := sorted(asked.avoid & set(dish.allergens)))
    ]
