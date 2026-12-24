"""What a user's assistant was asked for, for checks when a dish is added or an order previewed.

"Dinner under 300 for my son, he is allergic to peanuts" often reaches the server as a search,
then a cart and a preview that no longer mention the limit or the peanuts. Neither is in the
saved profile, so nothing else would notice. The calls are already in the audit log, so the
cart, the preview and the order can compare themselves with what was asked.

Until the next order (or `HOLDS_FOR`), these hold and are refused, not just pointed out:

- an allergen a search left out, and a diet it gave for a person ("Jain", "my friend is
  vegetarian"; not "a veg biryani", which says what one dish is). The user can say that a dish
  is fine all the same: the assistant then adds it with `allowed_anyway`, which counts only for
  that dish, and only after a refusal it could have told them about;
- a limit for the whole order: a `max_total` sent with a preview, or a search that says so
  ("300 in all"). Another `max_total` takes its place, and the preview says that it did.

A price or time limit of a search may have been meant per dish, or for another search, so those
are warnings. The saved profile is enforced elsewhere.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select

from twiggy.core.catalog import read_request
from twiggy.core.errors import DomainError
from twiggy.core.query_diet import DIET_OF_PERSON, FOR_OTHER, MEAT, some_are_veg
from twiggy.core.types import Ctx, Message
from twiggy.db.models import AuditEvent, Dish, Order, Restaurant

NOT_AS_ASKED = ("asked_to_avoid", "earlier_searches_not_checked")
LOOK_BACK = timedelta(minutes=30)  # for the warnings
HOLDS_FOR = timedelta(hours=2)
MAX_SEARCHES = 50  # different ones; with more, the oldest are not read, and that is said
_SEARCHES = ("search_restaurants", "get_menu")
JAIN, VEG = "jain", "veg"  # held like an allergen's tag
_ANY = "*"  # a refused preview or order names every dish that is wrong

_WHOLE_ORDER = re.compile(
    r"\b(?:in\s+all|total|altogether|(?:whole|entire)\s+(?:order|bill|meal)|for\s+(?:all|both|everyone)"
    r"|includ(?:es?|ing)\s+(?:delivery|everything|all|tax\w*|charges)|(?:everything|charges)\s+includ\w+)\b",
    re.IGNORECASE,
)
_EACH = re.compile(
    r"\b(?:each|apiece|per\s+(?:dish|person|head|plate|piece|item))\b", re.IGNORECASE
)
_STRICT = re.compile(r"\b(?:strict(?:ly)?|pure(?:ly)?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Asked:
    max_price: int | None = None  # from the latest search that had a limit
    max_eta: int | None = None  # likewise
    max_total: int | None = None  # the latest limit given for the whole order
    # What must not be in it (an allergen's tag, JAIN or VEG), and the call that first said so.
    avoid: Mapping[str, str] = field(default_factory=dict[str, str])
    refused: Mapping[str, str] = field(default_factory=dict[str, str])  # dish id: last refusal
    fine: Mapping[str, str] = field(default_factory=dict[str, str])  # dish id: the user's word
    all_read: bool = True  # False when there were too many searches to read them all


@dataclass(frozen=True)
class _Search:
    max_price: int | None
    max_eta: int | None
    max_total: int | None
    avoid: frozenset[str]


def _lower(*limits: int | None) -> int | None:
    return min((n for n in limits if n is not None), default=None)


def _read(
    query: str | None, price: int | None, eta: int | None, restaurants: Sequence[Restaurant]
) -> _Search:
    """One search's arguments, read as the search itself read them."""
    request = read_request(query, restaurants)
    said = query or ""
    avoid: set[str] = set(request.diet.exclude)
    # "A Jain thali and a chicken curry": the diet is one dish's, not the order's.
    if not (some_are_veg(said) or any(MEAT.fullmatch(w) for w in request.words)):
        if request.diet.jain_only:
            avoid.add(JAIN)
        elif request.diet.veg_only and any(
            p.search(said) for p in (DIET_OF_PERSON, FOR_OTHER, _STRICT)
        ):
            avoid.add(VEG)
    stated = request.limits.max_price
    in_all = _WHOLE_ORDER.search(said) is not None and _EACH.search(said) is None
    return _Search(
        max_price=_lower(price, stated),
        max_eta=_lower(eta, request.limits.max_eta),
        max_total=stated if in_all else None,
        avoid=frozenset(avoid),
    )


async def what_was_asked(ctx: Ctx) -> Asked:
    """What the caller's assistant was asked for since their last order.

    Only for outside assistants: on our own pages the user acts, and Genie keeps its own
    record of what they said.
    """
    if ctx.via != "agent":
        return Asked()
    now = ctx.now()
    since = now - HOLDS_FOR
    # The order itself, not a call to place_order: that also answers a used confirmation.
    ordered_at = await ctx.session.scalar(
        select(func.max(Order.placed_at)).where(
            Order.user_id == ctx.user_id, Order.placed_at > since
        )
    )
    mine = (AuditEvent.user_id == ctx.user_id) & (AuditEvent.at > (ordered_at or since))
    # The same search repeated, or one with nothing in it, takes up none of the limit.
    args = AuditEvent.detail["args"]
    query, price = args["query"].astext, args["max_price"].astext
    eta = args["max_eta_minutes"].astext
    rows = await ctx.session.execute(
        select(
            query,
            price,
            eta,
            func.min(AuditEvent.id),  # ids are in the order the calls were made
            func.max(AuditEvent.id),
            func.max(AuditEvent.at),
        )
        .where(
            mine,
            AuditEvent.outcome == "ok",
            AuditEvent.tool.in_(_SEARCHES),
            or_(query.is_not(None), price.is_not(None), eta.is_not(None)),
        )
        .group_by(query, price, eta)
        .order_by(func.max(AuditEvent.id).desc())
        .limit(MAX_SEARCHES + 1)
    )
    searches = rows.all()
    restaurants = (
        list(await ctx.session.scalars(select(Restaurant).order_by(Restaurant.id)))
        if searches
        else []
    )
    max_price: int | None = None
    max_eta: int | None = None
    max_total: int | None = None
    limited_at = ""
    avoid: dict[str, str] = {}
    for said, stated_price, stated_eta, first, last, at in searches[:MAX_SEARCHES]:
        price_arg = int(stated_price) if stated_price is not None else None
        eta_arg = int(stated_eta) if stated_eta is not None else None
        found = _read(said, price_arg, eta_arg, restaurants)
        if at > now - LOOK_BACK:
            max_price = found.max_price if max_price is None else max_price
            max_eta = found.max_eta if max_eta is None else max_eta
        if found.max_total is not None and last > limited_at:
            max_total, limited_at = found.max_total, last
        for tag in found.avoid:
            avoid[tag] = min(first, avoid.get(tag, first))

    # Whatever became of the preview, its limit was the user's.
    limit = args["max_total"].astext
    previewed = (
        await ctx.session.execute(
            select(limit, AuditEvent.id)
            .where(mine, AuditEvent.tool == "preview_order", limit.is_not(None))
            .order_by(AuditEvent.id.desc())
            .limit(1)
        )
    ).first()
    if previewed is not None and previewed[1] > limited_at:
        max_total = int(previewed[0])

    refused: dict[str, str] = {}
    fine: dict[str, str] = {}
    if avoid:
        dish_id = args["dish_id"].astext
        adds = (AuditEvent.tool == "add_to_cart") & dish_id.is_not(None)
        for what, which in (
            (refused, AuditEvent.code == "asked_to_avoid"),
            (fine, (AuditEvent.outcome == "ok") & (args["allowed_anyway"].astext == "true")),
        ):
            found_rows = await ctx.session.execute(
                select(dish_id, func.max(AuditEvent.id)).where(mine, adds, which).group_by(dish_id)
            )
            what.update({dish: last for dish, last in found_rows.all()})
        for_all = await ctx.session.scalar(
            select(func.max(AuditEvent.id)).where(
                mine,
                AuditEvent.code == "asked_to_avoid",
                AuditEvent.tool.in_(("preview_order", "place_order")),
            )
        )
        if for_all is not None:
            refused[_ANY] = for_all
    return Asked(
        max_price=max_price,
        max_eta=max_eta,
        max_total=max_total,
        avoid=avoid,
        refused=refused,
        fine=fine,
        all_read=len(searches) <= MAX_SEARCHES,
    )


def _unwanted(asked: Asked, dish: Dish) -> list[str]:
    """What `dish` has, or is, that a search left out."""
    found = sorted(tag for tag in asked.avoid if tag in dish.allergens)
    if VEG in asked.avoid and dish.veg_type != "veg":
        found.append(VEG)
    if JAIN in asked.avoid and not (dish.jain_friendly and dish.veg_type == "veg"):
        found.append(JAIN)
    return found


def _why(dish: Dish, tags: Sequence[str]) -> str:
    allergens = [t.replace("_", " ") for t in tags if t not in (JAIN, VEG)]
    parts = [f"contains {', '.join(allergens)}"] if allergens else []
    if JAIN in tags:
        parts.append("is not Jain-friendly")
    elif VEG in tags:
        parts.append("is not vegetarian")
    return f"{dish.name} {' and '.join(parts)}"


def _held(asked: Asked, dish: Dish, word: Mapping[str, str]) -> list[str]:
    """The same, without what `word` (dish id: a call) came after."""
    since = max(word.get(dish.id, ""), word.get(_ANY, ""))
    return [tag for tag in _unwanted(asked, dish) if asked.avoid[tag] > since]


def avoided_error(asked: Asked, dish: Dish, *, allowed_anyway: bool) -> DomainError | None:
    """Why `dish` cannot be added, if it is something this order was to be without.

    `allowed_anyway` is the assistant's word that the user allows it. It counts once the
    assistant has been told what is wrong with the dish: before that, nobody can have asked."""
    held = _held(asked, dish, asked.fine)
    if not held or (allowed_anyway and not _held(asked, dish, asked.refused)):
        return None
    return DomainError(
        "asked_to_avoid",
        f"{_why(dish, held)}, which this order was to be without: an earlier search said so. "
        "Nothing was added. Choose a dish that fits. Only if the user wants this one all the "
        "same (say, it is for someone else), tell them exactly this, and once they say it is "
        "fine, add it again with allowed_anyway.",
        severity="requires_buyer_input",
        details={"dish_id": dish.id, "asked_without": held},
    )


def avoided_in_cart_error(asked: Asked, dishes: Iterable[Dish]) -> DomainError | None:
    """The same for a whole cart, before it is priced or ordered."""
    found = [(dish, held) for dish in dishes if (held := _held(asked, dish, asked.fine))]
    if not found:
        return None
    return DomainError(
        "asked_to_avoid",
        f"{'; '.join(_why(dish, held) for dish, held in found)}. An earlier search asked for this "
        "order to be without that, so it cannot be ordered. Remove it (update_cart_item, "
        "quantity 0) and choose a dish that fits, or ask the user: if they say that dish is fine "
        "all the same, remove it and add it again with allowed_anyway.",
        severity="requires_buyer_input",
        details={
            "dishes": [
                {"dish_id": dish.id, "name": dish.name, "asked_without": held}
                for dish, held in found
            ]
        },
    )


def limit_raised(asked: Asked, max_total: int | None) -> list[Message]:
    """Said when a preview is held to more than the limit given before it."""
    before = asked.max_total
    if before is None or max_total is None or max_total <= before:
        return []
    return [
        Message(
            code="limit_raised",
            severity="requires_buyer_review",
            content=f"The limit for this order was ₹{before:,}, and this preview was held to "
            f"₹{max_total:,} instead. Unless the user said so themselves, tell them before they "
            "confirm.",
        )
    ]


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
    """One message for each dish that has what the user's searches left out, and one if some
    searches were too long ago to be read."""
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
            content=f"{_why(dish, found)}, which an earlier search asked to leave out. Say so to "
            "the user before they confirm.",
        )
        for dish in dishes
        if (found := _unwanted(asked, dish))
    ]
    return found_in if asked.all_read else [*found_in, unread]
