"""What a user's assistant searched for, for checks when a dish is added or an order previewed.

"Dinner under 300 for my son, he is allergic to peanuts" often reaches the server as a search,
then a cart and a preview that no longer mention the limit or the peanuts. Neither is in the
saved profile, so nothing else would notice. The searches are already in the audit log, so the
cart and the preview can compare themselves with what was asked and say so.

These are warnings, not refusals: the limit may have been meant per dish, and the user may have
changed their mind. The saved profile, and a limit sent as `max_total`, are enforced elsewhere.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, or_, select

from twiggy.core.catalog import read_request
from twiggy.core.types import Ctx, Message
from twiggy.db.models import AuditEvent, Dish, Restaurant

NOT_AS_ASKED = ("asked_to_avoid", "earlier_searches_not_checked")
LOOK_BACK = timedelta(minutes=30)
MAX_SEARCHES = 50  # different ones; with more, the oldest are not read, and that is said
_SEARCHES = ("search_restaurants", "get_menu")


@dataclass(frozen=True)
class Asked:
    max_price: int | None = None  # from the latest search that had a limit
    max_eta: int | None = None  # likewise
    avoid: frozenset[str] = frozenset()  # allergens left out of any of the searches
    all_read: bool = True  # False when there were too many searches to read them all


def _lower(*limits: int | None) -> int | None:
    return min((n for n in limits if n is not None), default=None)


def _read(
    query: str | None, price: int | None, eta: int | None, restaurants: Sequence[Restaurant]
) -> Asked:
    """One search's arguments, read as the search itself read them."""
    request = read_request(query, restaurants)
    return Asked(
        max_price=_lower(price, request.limits.max_price),
        max_eta=_lower(eta, request.limits.max_eta),
        avoid=frozenset(request.diet.exclude),
    )


async def what_was_asked(ctx: Ctx) -> Asked:
    """What the caller's searches asked for since their last order.

    Only for outside assistants: on our own pages the user acts, and Genie keeps its own
    record of what they said.
    """
    if ctx.via != "agent":
        return Asked()
    mine = (AuditEvent.user_id == ctx.user_id) & (AuditEvent.outcome == "ok")
    since = ctx.now() - LOOK_BACK
    ordered_at = await ctx.session.scalar(
        select(func.max(AuditEvent.at)).where(
            mine, AuditEvent.tool == "place_order", AuditEvent.at > since
        )
    )
    # The same search repeated, or one with nothing in it, takes up none of the limit.
    args = AuditEvent.detail["args"]
    query, price = args["query"].astext, args["max_price"].astext
    eta = args["max_eta_minutes"].astext
    rows = await ctx.session.execute(
        select(query, price, eta)
        .where(
            mine,
            AuditEvent.tool.in_(_SEARCHES),
            AuditEvent.at > (ordered_at or since),
            or_(query.is_not(None), price.is_not(None), eta.is_not(None)),
        )
        .group_by(query, price, eta)
        .order_by(func.max(AuditEvent.at).desc())
        .limit(MAX_SEARCHES + 1)
    )
    searches = rows.all()
    if not searches:
        return Asked()
    restaurants = list(await ctx.session.scalars(select(Restaurant).order_by(Restaurant.id)))
    max_price: int | None = None
    max_eta: int | None = None
    avoid: frozenset[str] = frozenset()
    for said, *stated in searches[:MAX_SEARCHES]:
        limits = [int(n) if n is not None else None for n in stated]
        found = _read(said, limits[0], limits[1], restaurants)
        max_price = found.max_price if max_price is None else max_price
        max_eta = found.max_eta if max_eta is None else max_eta
        avoid |= found.avoid
    return Asked(max_price, max_eta, avoid, all_read=len(searches) <= MAX_SEARCHES)


def above_search_limit(asked: Asked, total: int) -> list[Message]:
    limit = asked.max_price
    if limit is None or total <= limit:
        return []
    return [
        Message(
            code="above_search_limit",
            severity="requires_buyer_review",
            content=f"An earlier search was limited to ₹{limit:,}, and this order comes to "
            f"₹{total:,}. If ₹{limit:,} is the user's limit for this whole order, change the cart "
            "and preview again before asking them to confirm. If it was for each dish, tell them "
            "the total. If it was for something else, ignore this.",
        )
    ]


def later_than_asked(asked: Asked, eta: int) -> list[Message]:
    limit = asked.max_eta
    if limit is None or eta <= limit:
        return []
    return [
        Message(
            code="later_than_asked",
            severity="requires_buyer_review",
            content=f"An earlier search asked for delivery within {limit} minutes, and this order "
            f"takes about {eta}. If that is for this order, tell the user before they confirm, "
            "or offer something quicker.",
        )
    ]


def asked_to_avoid(asked: Asked, dishes: Iterable[Dish]) -> list[Message]:
    """One message for each dish with an allergen the user's searches left out, and one if
    some searches were too long ago to be read."""
    unread = Message(
        code="earlier_searches_not_checked",
        severity="requires_buyer_review",
        content="There have been too many searches to check this against all of them. If the user "
        "named an allergy or anything else to leave out that is not in their profile, make sure "
        "no dish here has it before going on.",
    )
    found_in = [
        Message(
            code="asked_to_avoid",
            severity="requires_buyer_review",
            content=f"{dish.name} contains {', '.join(a.replace('_', ' ') for a in found)}, "
            "which an earlier search asked to leave out. Replace it with a dish that does not, "
            "unless that was about a different order or they have since said it is fine.",
        )
        for dish in dishes
        if (found := sorted(asked.avoid & set(dish.allergens)))
    ]
    return found_in if asked.all_read else [*found_in, unread]
