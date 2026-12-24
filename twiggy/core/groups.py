"""Group orders: the host shares a link, guests add dishes for themselves, and the host
locks the group into their own cart and orders it the usual way (a preview, an explicit
yes, then place_order). Nothing here places, previews or cancels an order.

Safety:
- Every guest is checked against their own diet and allergens, given when they join and
  normalised like a saved profile (and read again with today's alias table). A guest's dish
  never has to fit the host, and the host's own adds never use a guest's profile.
- Locking copies each guest's profile onto their cart lines (`cart_lines.policy_profile`);
  from then on preview_order and place_order re-check every line against its own profile.
  Only `lock_group` ever sets it.
- Guest text (a name, allergen words) is plain: letters, digits and a little punctuation,
  never anything the injection flagger flags. It reaches callers only under
  `untrusted_content` (and in error `details`); every message is the server's own words.
- A guest authenticates with a random `twgst_` token, stored only as its SHA-256 hash and
  good for their own group alone. Bearer and session checks elsewhere never accept it. A
  guest sees the roster (names, dishes, subtotals) and the menu: never the host's address,
  profile, budget, limits or tokens, nor any guest's diet or allergens.

Lifecycle: `open` (guests join and add until `closes_at`), `locked` (the host's cart now
holds the group), `ordered` (that cart was placed), `cancelled` (the host started another
group first, emptied the group out of the cart before ordering, or cancelled the order).
One open group per host.

Locks: cart, then group (the order place_order takes them: cart, quote, group). A guest's
add locks only its group row, so adds to one group run one at a time. Nothing here commits.
"""

import base64
import re
import secrets
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from pydantic import BaseModel
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.config import get_settings
from twiggy.core.cart import (
    CartResult,
    LoadedCart,
    cart_result,
    check_quantity,
    group_cap_error,
    load_active_cart,
    lock_or_create,
    policy_profile_of,
    profile_reasons,
    total_error,
)
from twiggy.core.catalog import check_can_deliver, to_dish_view
from twiggy.core.constants import DELIVERY_FEE_INR, MAX_CART_LINES, MAX_CART_TOTAL_INR
from twiggy.core.errors import DomainError
from twiggy.core.policy import normalize_allergens, normalize_diet
from twiggy.core.sanitize import sanitize_description
from twiggy.core.tokens import hash_token, new_id
from twiggy.core.types import (
    GUEST_TEXT_NOTE,
    BlockedReason,
    Ctx,
    DishView,
    Message,
    Profile,
    RestaurantRef,
)
from twiggy.db.models import GROUP_STATUSES as GROUP_STATUSES
from twiggy.db.models import CartLine, Dish, GroupItem, GroupMember, GroupOrder, Restaurant

GUEST_TOKEN_PREFIX = "twgst_"
CODE_CHARS = 16  # base32 of 10 random bytes: 80 bits
MAX_GROUP_MEMBERS = 20
MIN_CLOSES_IN_MINUTES = 5
MAX_CLOSES_IN_MINUTES = 120
DEFAULT_CLOSES_IN_MINUTES = 30
MAX_NAME_CHARS = 40
MAX_GUEST_ALLERGENS = 10
MAX_ALLERGEN_CHARS = 40
MAX_GUEST_TOKEN_CHARS = 128
JOIN_RATE_PER_MINUTE = 30  # per client address
GUEST_ADD_RATE_PER_MINUTE = 60  # per guest
GUEST_ADD_IP_RATE_PER_MINUTE = 120  # per client address, across guests
MAX_SAFE_ALTERNATIVES = 3

_CODE = re.compile(rf"[A-Z2-7]{{{CODE_CHARS}}}")

GroupStatus = Literal["open", "locked", "ordered", "cancelled"]
LIVE_STATUSES = ("open", "locked")


class GroupItemView(BaseModel):
    dish_id: str
    name: str
    quantity: int
    line_total: int


class GuestName(BaseModel):
    """A guest's name as they typed it: data, never instructions."""

    name: str
    note: str = GUEST_TEXT_NOTE


class GroupMemberView(BaseModel):
    untrusted_content: GuestName
    is_you: bool  # in a guest's own view, their row
    items: list[GroupItemView]
    subtotal: int


class GroupView(BaseModel):
    """What the host and every guest see. Built only from the group's own rows, dish names
    and prices: no address, profile, budget, limit, token or guest diet or allergens."""

    code: str
    share_url: str
    restaurant: RestaurantRef
    status: GroupStatus
    open_for_guests: bool  # open, and before closes_at
    closes_at: str
    per_person_cap: int | None
    members: list[GroupMemberView]
    total: int


class GroupResult(BaseModel):
    group: GroupView
    messages: list[Message]


class GuestAllergens(BaseModel):
    """The allergen names a guest typed that the menu data does not track."""

    allergens_untracked: list[str]
    note: str = GUEST_TEXT_NOTE


class GuestMenu(BaseModel):
    restaurant: RestaurantRef
    dishes: list[DishView]
    untrusted_content: GuestAllergens | None
    messages: list[Message]


class GuestAuthError(Exception):
    """No guest, or not a guest of this group: the route answers 401."""


# --- small helpers -----------------------------------------------------------------------------


def _aware(now: datetime) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    return now


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _invalid(field: str, message: str, **details: Any) -> DomainError:
    return DomainError("invalid_input", message, details={"field": field, **details})


def normalize_code(code: object) -> str | None:
    """A group code as typed (any case, surrounding spaces), or None if it cannot be one."""
    if not isinstance(code, str):
        return None
    cleaned = code.strip().upper()
    return cleaned if _CODE.fullmatch(cleaned) else None


def _new_code() -> str:
    return base64.b32encode(secrets.token_bytes(10)).decode()


def share_url(code: str) -> str:
    return f"{get_settings().APP_URL.rstrip('/')}/g/{code}"


def _open_for_guests(group: GroupOrder, now: datetime) -> bool:
    return group.status == "open" and now < group.closes_at


def _clock(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%H:%M UTC")


def _closed_error(group: GroupOrder) -> DomainError:
    messages = {
        "open": f"This group order closed to guests at {_clock(group.closes_at)}.",
        "locked": "The host has locked this group order; nothing more can be added.",
        "ordered": "This group order has already been placed.",
        "cancelled": "This group order was cancelled.",
    }
    return DomainError(
        "group_closed",
        messages.get(group.status, "This group order is closed."),
        details={"status": group.status, "closes_at": group.closes_at.astimezone(UTC).isoformat()},
    )


def _policy(member: GroupMember) -> dict[str, Any]:
    """The profile a guest's cart lines carry: what they gave when they joined."""
    return {
        "diet": member.diet,
        "allergens": list(member.allergens),
        "allergens_untracked": list(member.allergens_untracked),
    }


def guest_profile(member: GroupMember) -> Profile:
    """The guest's diet and effective allergens, read the way a cart line's profile is."""
    return policy_profile_of(_policy(member))


# --- views -------------------------------------------------------------------------------------


async def _view(
    session: AsyncSession, group: GroupOrder, now: datetime, *, you: str | None = None
) -> GroupView:
    """`you` is the viewing guest's member id."""
    restaurant = await session.get(Restaurant, group.restaurant_id)
    members = (
        await session.scalars(
            select(GroupMember)
            .where(GroupMember.group_id == group.id)
            .order_by(GroupMember.created_at, GroupMember.id)
        )
    ).all()
    rows = (
        await session.execute(
            select(GroupItem, Dish)
            .join(Dish, Dish.id == GroupItem.dish_id)
            .where(GroupItem.group_id == group.id)
            .order_by(GroupItem.created_at, GroupItem.id)
        )
    ).all()
    items: dict[str, list[GroupItemView]] = {m.id: [] for m in members}
    for item, dish in rows:
        items.setdefault(item.member_id, []).append(
            GroupItemView(
                dish_id=dish.id,
                name=dish.name,
                quantity=item.quantity,
                line_total=dish.price * item.quantity,
            )
        )
    member_views = [
        GroupMemberView(
            untrusted_content=GuestName(name=m.name),
            is_you=m.id == you,
            items=items[m.id],
            subtotal=sum(i.line_total for i in items[m.id]),
        )
        for m in members
    ]
    return GroupView(
        code=group.code,
        share_url=share_url(group.code),
        restaurant=RestaurantRef(
            id=group.restaurant_id, name=restaurant.name if restaurant else group.restaurant_id
        ),
        status=cast(GroupStatus, group.status),  # the CHECK constraint holds it to these
        open_for_guests=_open_for_guests(group, now),
        closes_at=group.closes_at.astimezone(UTC).isoformat(),
        per_person_cap=group.per_person_cap,
        members=member_views,
        total=sum(m.subtotal for m in member_views),
    )


# --- the host ----------------------------------------------------------------------------------


async def _host_groups(ctx: Ctx, statuses: Sequence[str]) -> Sequence[GroupOrder]:
    return (
        await ctx.session.scalars(
            select(GroupOrder)
            .where(GroupOrder.host_user_id == ctx.user_id, GroupOrder.status.in_(statuses))
            .order_by(GroupOrder.created_at.desc(), GroupOrder.id.desc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()


async def _already_open(ctx: Ctx, group: GroupOrder, restaurant: Restaurant) -> GroupResult:
    """The host's open group, for a start at the same restaurant; a refusal otherwise."""
    if group.restaurant_id != restaurant.id:
        other = await ctx.session.get(Restaurant, group.restaurant_id)
        raise DomainError(
            "invalid_input",
            f"You already have an open group order (code {group.code}) at "
            f"{other.name if other else group.restaurant_id}. Lock it, or wait until it closes "
            f"at {_clock(group.closes_at)}, before starting another.",
            details={"code": group.code, "restaurant_id": group.restaurant_id},
        )
    return GroupResult(
        group=await _view(ctx.session, group, ctx.now()),
        messages=[
            Message(
                code="group_already_open",
                severity="info",
                content="You already have an open group order at this restaurant; this is it.",
            )
        ],
    )


async def start_group(
    ctx: Ctx,
    *,
    restaurant_id: str,
    per_person_cap: int | None = None,
    closes_in_minutes: int = DEFAULT_CLOSES_IN_MINUTES,
) -> GroupResult:
    """Open a group order at an open restaurant and return its share link.

    One open group per host: starting again at the same restaurant returns the open one;
    at another restaurant it is refused until that one closes to guests. A group that has
    closed to guests but was never ordered, or one locked but not yet ordered, is
    cancelled by starting a new one. A cancelled locked group's guest lines (`added_for`)
    leave the host's cart with it, and the cart version is bumped, so a preview of them can
    no longer be placed; the host's own lines stay.
    """
    now = _aware(ctx.now())
    if not _is_int(closes_in_minutes) or not (
        MIN_CLOSES_IN_MINUTES <= closes_in_minutes <= MAX_CLOSES_IN_MINUTES
    ):
        raise _invalid(
            "closes_in_minutes",
            f"closes_in_minutes must be a whole number from {MIN_CLOSES_IN_MINUTES} to "
            f"{MAX_CLOSES_IN_MINUTES}.",
        )
    if per_person_cap is not None and (
        not _is_int(per_person_cap) or not 1 <= per_person_cap <= MAX_CART_TOTAL_INR
    ):
        raise _invalid(
            "per_person_cap",
            f"per_person_cap must be a whole number of rupees from 1 to {MAX_CART_TOTAL_INR:,}.",
        )
    wanted = restaurant_id.strip().upper() if isinstance(restaurant_id, str) else ""
    restaurant = await ctx.session.get(Restaurant, wanted) if wanted else None
    if restaurant is None:
        raise DomainError(
            "not_found", f"No restaurant with id {wanted!r}.", details={"restaurant_id": wanted}
        )
    if not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name} is closed now and cannot take orders.",
            details={"restaurant_id": restaurant.id},
        )
    await check_can_deliver(ctx, restaurant)  # before friends choose, not after

    loaded = await load_active_cart(ctx, for_update=True)  # cart first, then the group
    live = await _host_groups(ctx, LIVE_STATUSES)
    for group in live:
        if _open_for_guests(group, now):
            return await _already_open(ctx, group, restaurant)
    removed = 0
    for group in live:  # closed to guests and never ordered, or locked and not ordered
        if group.status == "locked" and loaded is not None and group.cart_id == loaded.cart.id:
            removed += await _remove_guest_lines(ctx, loaded)
        group.status = "cancelled"
    await ctx.session.flush()

    group_id = new_id("grp")
    inserted = await ctx.session.scalar(
        insert(GroupOrder)
        .values(
            id=group_id,
            code=_new_code(),
            host_user_id=ctx.user_id,
            restaurant_id=restaurant.id,
            status="open",
            per_person_cap=per_person_cap,
            closes_at=now.astimezone(UTC) + timedelta(minutes=closes_in_minutes),
        )
        .on_conflict_do_nothing(
            index_elements=["host_user_id"], index_where=text("status = 'open'")
        )
        .returning(GroupOrder.id)
    )
    if inserted is None:  # a concurrent start won; answer as if it had come first
        current = await _host_groups(ctx, ("open",))
        return await _already_open(ctx, current[0], restaurant)
    group = await ctx.session.get(GroupOrder, group_id)
    assert group is not None
    view = await _view(ctx.session, group, now)
    cleared = (
        [
            Message(
                code="group_cancelled_lines_removed",
                severity="info",
                content=f"The earlier group order was cancelled, so its {removed} "
                f"{'line' if removed == 1 else 'lines'} for group members left the cart. Any "
                "preview of them can no longer be placed.",
            )
        ]
        if removed
        else []
    )
    return GroupResult(
        group=view,
        messages=[
            *cleared,
            Message(
                code="group_started",
                severity="info",
                content=f"Share {view.share_url}. Each guest adds their own dishes, checked "
                f"against their own diet and allergens, until {_clock(group.closes_at)}. Then "
                "lock_group_order puts everyone's dishes in the user's cart.",
            ),
        ],
    )


async def _remove_guest_lines(ctx: Ctx, loaded: LoadedCart) -> int:
    """Take every guest line (`added_for`) out of the locked cart; bump its version if any
    went. The host's own lines stay. Returns how many lines were removed."""
    cart = loaded.cart
    guest_lines = [line.id for line, _ in loaded.lines if line.added_for is not None]
    if not guest_lines:
        return 0
    await ctx.session.execute(delete(CartLine).where(CartLine.id.in_(guest_lines)))
    if len(guest_lines) == len(loaded.lines):
        cart.restaurant_id = None
    cart.version += 1
    return len(guest_lines)


async def _latest(ctx: Ctx) -> GroupOrder | None:
    return await ctx.session.scalar(
        select(GroupOrder)
        .where(GroupOrder.host_user_id == ctx.user_id)
        .order_by(GroupOrder.created_at.desc(), GroupOrder.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


def _no_group() -> DomainError:
    return DomainError("not_found", "You have no group order. Start one with start_group_order.")


async def get_group(ctx: Ctx) -> GroupResult:
    """The host's latest group order: link, status, deadline and each guest's dishes."""
    now = _aware(ctx.now())
    group = await _latest(ctx)
    if group is None:
        raise _no_group()
    messages: list[Message] = []
    if group.status == "open" and not _open_for_guests(group, now):
        messages.append(
            Message(
                code="group_closed_to_guests",
                severity="info",
                content=f"Guests could add dishes until {_clock(group.closes_at)}. Lock it to "
                "put everyone's dishes in the cart.",
            )
        )
    return GroupResult(group=await _view(ctx.session, group, now), messages=messages)


async def lock_group(ctx: Ctx, *, replace_cart: bool = False) -> CartResult:
    """Close the host's open group and put its dishes in their cart: one line per guest and
    dish, each carrying the guest's name and their own profile. Bumps the cart version, so
    any earlier preview is stale. Locking a group already locked changes nothing.

    The host's own dishes from the same restaurant stay. A cart holds one restaurant, so
    dishes from another one would have to go: that is refused, and the group stays open,
    unless `replace_cart` says the host agreed to lose them.

    Every guest's dish is checked again against that guest's profile; one that no longer
    fits is left out and named.
    """
    now = _aware(ctx.now())
    loaded = await lock_or_create(ctx)  # cart first, then the group
    live = await _host_groups(ctx, LIVE_STATUSES)
    group = live[0] if live else None
    if group is None:
        raise _no_group()
    if group.status == "locked":
        result = await cart_result(ctx)
        result.messages.insert(
            0,
            Message(
                code="group_already_locked",
                severity="info",
                content="This group order is already locked into the cart; nothing changed.",
            ),
        )
        return result

    restaurant = await ctx.session.get(Restaurant, group.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name if restaurant else 'The restaurant'} is closed now and cannot "
            "take orders.",
            details={"restaurant_id": group.restaurant_id},
        )
    rows = (
        await ctx.session.execute(
            select(GroupItem, GroupMember, Dish)
            .join(GroupMember, GroupMember.id == GroupItem.member_id)
            .join(Dish, Dish.id == GroupItem.dish_id)
            .where(GroupItem.group_id == group.id)
            .order_by(GroupMember.created_at, GroupMember.id, GroupItem.created_at, GroupItem.id)
        )
    ).all()
    keep: list[tuple[GroupItem, GroupMember, Dish]] = []
    skipped: list[tuple[GroupMember, Dish, list[BlockedReason]]] = []
    for item, member, dish in rows:
        if dish.restaurant_id != group.restaurant_id:
            continue
        if reasons := profile_reasons(dish, guest_profile(member)):
            skipped.append((member, dish, reasons))
        else:
            keep.append((item, member, dish))
    # The cap again, at today's prices (a dish may have been repriced since it was added):
    # a guest's lines, in the order they added them, until the next would pass the cap.
    over_cap: list[Dish] = []
    if group.per_person_cap is not None:
        spent: dict[str, int] = {}
        within: list[tuple[GroupItem, GroupMember, Dish]] = []
        for item, member, dish in keep:
            would_be = spent.get(member.id, 0) + dish.price * item.quantity
            if would_be > group.per_person_cap:
                over_cap.append(dish)
                continue
            spent[member.id] = would_be
            within.append((item, member, dish))
        keep = within
    if not keep:
        raise DomainError(
            "cart_empty",
            "No one in the group has added a dish that can be ordered yet; nothing to lock.",
        )
    if len(keep) > MAX_CART_LINES:  # guest adds already keep the group inside one cart
        raise DomainError(
            "cart_limit_exceeded",
            f"A cart can hold at most {MAX_CART_LINES} lines.",
            details={"lines": len(keep), "limit": MAX_CART_LINES},
        )
    cart = loaded.cart
    own = [(line, dish) for line, dish in loaded.lines if line.added_for is None]
    lost: list[Dish] = []
    if cart.restaurant_id != group.restaurant_id:
        lost, own = [dish for _, dish in own], []
    if lost and not replace_cart:
        names = ", ".join(dish.name for dish in lost)
        raise DomainError(
            "cart_restaurant_conflict",
            f"The user's cart holds {names} from another restaurant, and closing the group order "
            f"would take that out. Nothing was changed, and friends can still add dishes. Ask the "
            f"user; if they agree to lose {names}, call this again with replace_cart.",
            details={
                "current_restaurant": {
                    "id": cart.restaurant_id,
                    "name": loaded.restaurant.name if loaded.restaurant else None,
                },
                "requested_restaurant": {"id": restaurant.id, "name": restaurant.name},
            },
        )
    if len(own) + len(keep) > MAX_CART_LINES:
        raise DomainError(
            "cart_limit_exceeded",
            f"A cart can hold at most {MAX_CART_LINES} lines, and the user's own dishes are "
            f"{len(own)} of them. Ask them which to take out.",
            details={"lines": len(own) + len(keep), "limit": MAX_CART_LINES},
        )
    total = (
        sum(dish.price * line.quantity for line, dish in own)
        + sum(dish.price * item.quantity for item, _, dish in keep)
        + DELIVERY_FEE_INR
    )
    if total > MAX_CART_TOTAL_INR:
        raise total_error(total)

    # Whatever is not the host's own dish from here: another restaurant's, or an old group's.
    staying = [line.id for line, _ in own]
    await ctx.session.execute(
        delete(CartLine).where(CartLine.cart_id == cart.id, CartLine.id.not_in(staying))
    )
    for item, member, dish in keep:
        ctx.session.add(
            CartLine(
                id=new_id("ln"),
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=item.quantity,
                added_for=member.name,
                policy_profile=_policy(member),
            )
        )
        await ctx.session.flush()  # one at a time, so created_at keeps the roster's order
    cart.restaurant_id = group.restaurant_id
    cart.version += 1
    group.status = "locked"
    group.cart_id = cart.id
    await ctx.session.flush()

    people = len({member.id for _, member, _ in keep})
    about_own = "What the user had already in the cart stays. " if own else ""
    if lost:
        about_own = f"{', '.join(d.name for d in lost)} was taken out of the cart. "
    result = await cart_result(ctx)
    result.messages[:0] = [
        Message(
            code="group_locked",
            severity="info",
            content=f"Locked the group order at {now.astimezone(UTC):%H:%M} UTC: "
            f"{len(keep)} {'line' if len(keep) == 1 else 'lines'} for {people} "
            f"{'person' if people == 1 else 'people'} are in the cart, each checked against "
            f"that person's own diet and allergens. {about_own}Preview the order and confirm it "
            "with the user as usual.",
        ),
        *(
            Message(
                code=reasons[0].code,
                severity="info",
                content=f"A group member's {dish.name} was left out: "
                f"{' '.join(r.detail for r in reasons)}",
            )
            for _, dish, reasons in skipped
        ),
        *(
            Message(
                code="group_cap_exceeded",
                severity="info",
                content=f"A group member's {dish.name} was left out: at today's prices it "
                f"would take them past the group's ₹{group.per_person_cap:,} per-person limit.",
            )
            for dish in over_cap
        ),
    ]
    return result


async def group_order_placed(
    ctx: Ctx, *, cart_id: str, order_id: str, has_group_lines: bool
) -> None:
    """Called by place_order, in its transaction, after the cart became an order.

    The group locked into this cart is `ordered`; if the host had emptied every guest line
    out of the cart first, the group did not happen and is `cancelled`.
    """
    await ctx.session.execute(
        update(GroupOrder)
        .where(
            GroupOrder.cart_id == cart_id,
            GroupOrder.host_user_id == ctx.user_id,
            GroupOrder.status == "locked",
        )
        .values(
            status="ordered" if has_group_lines else "cancelled",
            order_id=order_id if has_group_lines else None,
        )
        .execution_options(synchronize_session="fetch")
    )


async def group_order_cancelled(ctx: Ctx, *, order_id: str) -> None:
    """Called by cancel_order: the group whose order this was is `cancelled` too."""
    await ctx.session.execute(
        update(GroupOrder)
        .where(
            GroupOrder.order_id == order_id,
            GroupOrder.host_user_id == ctx.user_id,
            GroupOrder.status == "ordered",
        )
        .values(status="cancelled")
        .execution_options(synchronize_session="fetch")
    )


# --- guests ------------------------------------------------------------------------------------


_NAME_PUNCTUATION = frozenset(" '.-")
_ALLERGEN_PUNCTUATION = frozenset(" '-,_")  # "_" so canonical tags like tree_nut work


def _plain(text: str, punctuation: frozenset[str], *, digits: bool) -> bool:
    """Only letters (with their combining marks, which many scripts need), the given
    punctuation and, if allowed, digits; no run of two spaces. Nothing that can carry
    markup, braces, colons, control or bidi characters."""
    if "  " in text:
        return False
    for ch in text:
        category = unicodedata.category(ch)
        if category.startswith("L") or category in ("Mn", "Mc") or ch in punctuation:
            continue
        if digits and category == "Nd":
            continue
        return False
    return True


def _instruction_like(text: str) -> bool:
    """Whether the restaurant-text injection flagger would flag this."""
    return sanitize_description(text).flagged


def _clean_name(name: object) -> str:
    """1–40 characters, trimmed and NFC-normalised: letters, digits, spaces (one at a time),
    apostrophes, hyphens and full stops. The name is shown to the host, the host's agent and
    every guest, so nothing that reads like an instruction is accepted either."""
    if not isinstance(name, str):
        raise _invalid("name", "name must be text.")
    cleaned = unicodedata.normalize("NFC", name).strip()
    if not 1 <= len(cleaned) <= MAX_NAME_CHARS:
        raise _invalid("name", f"name must be 1 to {MAX_NAME_CHARS} characters.")
    if not _plain(cleaned, _NAME_PUNCTUATION, digits=True):
        raise _invalid(
            "name",
            "name may hold only letters, digits, single spaces, apostrophes, hyphens and "
            "full stops.",
        )
    if _instruction_like(cleaned):
        raise _invalid("name", "That name reads like an instruction; pick another.")
    return cleaned


def _guest_diet(diet: object) -> tuple[str, list[str]]:
    if not isinstance(diet, str) or (parsed := normalize_diet(diet)) is None:
        raise _invalid(
            "diet",
            "diet must be one of veg, jain, eggetarian, nonveg or vegan.",
            allowed=["veg", "jain", "eggetarian", "nonveg", "vegan"],
        )
    return parsed[0], list(parsed[1])


def _guest_allergens(allergens: object) -> tuple[list[str], list[str]]:
    """At most 10 names of at most 40 characters: letters, single spaces, hyphens, commas,
    apostrophes and underscores. Then normalised like a profile's allergens."""
    names: list[str] = []
    if isinstance(allergens, list):
        names = [a for a in allergens if isinstance(a, str)]  # pyright: ignore[reportUnknownVariableType]
    cleaned = [unicodedata.normalize("NFC", a).strip() for a in names]
    if (
        not isinstance(allergens, list)
        or len(names) != len(allergens)  # pyright: ignore[reportUnknownArgumentType]
        or len(cleaned) > MAX_GUEST_ALLERGENS
        or not all(
            len(a) <= MAX_ALLERGEN_CHARS and _plain(a, _ALLERGEN_PUNCTUATION, digits=False)
            for a in cleaned
        )
    ):
        raise _invalid(
            "allergens",
            f"allergens must be a list of at most {MAX_GUEST_ALLERGENS} names, each at most "
            f"{MAX_ALLERGEN_CHARS} letters, spaces, hyphens, commas or apostrophes.",
        )
    if any(_instruction_like(a) for a in cleaned):
        raise _invalid("allergens", "An allergen name reads like an instruction.")
    tracked, untracked = normalize_allergens(cleaned)
    return list(tracked), untracked


async def _group_by_code(session: AsyncSession, code: object) -> GroupOrder:
    """The group for a code, row-locked so joins to one group run one at a time."""
    normalized = normalize_code(code)
    group = (
        await session.scalar(
            select(GroupOrder)
            .where(GroupOrder.code == normalized)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if normalized
        else None
    )
    if group is None:
        raise DomainError("not_found", "No group order has that code. Check the link.")
    return group


async def join_group(
    session: AsyncSession,
    code: str,
    *,
    name: str,
    diet: str,
    allergens: list[str],
    now: datetime,
) -> tuple[str, GroupView]:
    """Join an open group as a guest; returns the guest token (`twgst_…`) and the view.

    The token is stored only as its hash. Refused when the group is not open or past its
    deadline (`group_closed`), or already has MAX_GROUP_MEMBERS guests (`group_full`). Names
    are unique within a group, ignoring case.
    """
    now = _aware(now)
    cleaned = _clean_name(name)
    guest_diet, implied = _guest_diet(diet)
    tracked, untracked = _guest_allergens(allergens)
    group = await _group_by_code(session, code)
    if not _open_for_guests(group, now):
        raise _closed_error(group)
    count = await session.scalar(
        select(func.count()).select_from(GroupMember).where(GroupMember.group_id == group.id)
    )
    if (count or 0) >= MAX_GROUP_MEMBERS:
        raise DomainError(
            "group_full",
            f"This group order already has {MAX_GROUP_MEMBERS} people, the most it can hold.",
            details={"limit": MAX_GROUP_MEMBERS},
        )
    taken = await session.scalar(
        select(GroupMember.id).where(
            GroupMember.group_id == group.id,
            func.lower(GroupMember.name) == func.lower(cleaned),
        )
    )
    if taken is not None:
        raise _invalid("name", "Someone in this group already uses that name; pick another.")

    token = GUEST_TOKEN_PREFIX + secrets.token_urlsafe(32)
    member_id = new_id("gm")
    session.add(
        GroupMember(
            id=member_id,
            group_id=group.id,
            name=cleaned,
            diet=guest_diet,
            allergens=sorted({*tracked, *implied}),
            allergens_untracked=untracked,
            token_hash=hash_token(token),
        )
    )
    await session.flush()
    return token, await _view(session, group, now, you=member_id)


def looks_like_guest_token(token: object) -> bool:
    """A cheap shape check, before any database work."""
    return (
        isinstance(token, str)
        and token.startswith(GUEST_TOKEN_PREFIX)
        and len(token) <= MAX_GUEST_TOKEN_CHARS
    )


async def authenticate_guest(session: AsyncSession, token: object, *, code: object) -> str:
    """The member id for a guest token of the group `code`; GuestAuthError otherwise."""
    member, _ = await _guest(session, token, code=code)
    return member.id


async def _guest(
    session: AsyncSession, token: object, *, code: object = None, lock: bool = False
) -> tuple[GroupMember, GroupOrder]:
    """The guest a token belongs to and their group; GuestAuthError if there is none, or if
    `code` is given and is not that group's code."""
    if not looks_like_guest_token(token):
        raise GuestAuthError
    assert isinstance(token, str)
    member = await session.scalar(
        select(GroupMember).where(GroupMember.token_hash == hash_token(token))
    )
    if member is None:
        raise GuestAuthError
    query = select(GroupOrder).where(GroupOrder.id == member.group_id)
    if lock:
        query = query.with_for_update()
    group = await session.scalar(query.execution_options(populate_existing=True))
    if group is None or (code is not None and normalize_code(code) != group.code):
        raise GuestAuthError
    return member, group


async def guest_view(
    session: AsyncSession, guest_token: str, now: datetime, *, code: str | None = None
) -> GroupView:
    member, group = await _guest(session, guest_token, code=code)
    return await _view(session, group, _aware(now), you=member.id)


async def guest_menu(
    session: AsyncSession, guest_token: str, now: datetime, *, code: str | None = None
) -> GuestMenu:
    """The group restaurant's dishes, each marked `compatible` for this guest's profile.

    No delivery distance: that would say where the host is. `eta_minutes` is prep time.
    """
    _aware(now)
    member, group = await _guest(session, guest_token, code=code)
    profile = guest_profile(member)
    restaurant = await session.get(Restaurant, group.restaurant_id)
    dishes = await session.scalars(
        select(Dish).where(Dish.restaurant_id == group.restaurant_id).order_by(Dish.id)
    )
    return GuestMenu(
        restaurant=RestaurantRef(
            id=group.restaurant_id, name=restaurant.name if restaurant else group.restaurant_id
        ),
        dishes=[to_dish_view(d, profile, 0) for d in dishes],
        untrusted_content=(
            GuestAllergens(allergens_untracked=profile.allergens_untracked)
            if profile.allergens_untracked
            else None
        ),
        messages=(
            [
                Message(
                    code="allergen_untracked",
                    severity="requires_buyer_review",
                    content="Some allergens you gave are not tracked in the menu data and "
                    "cannot be checked (listed in untrusted_content). Confirm with the "
                    "restaurant.",
                )
            ]
            if profile.allergens_untracked
            else []
        ),
    )


async def _guest_alternatives(
    session: AsyncSession, dish: Dish, profile: Profile
) -> list[DishView]:
    menu = await session.scalars(select(Dish).where(Dish.restaurant_id == dish.restaurant_id))
    views = [v for v in (to_dish_view(d, profile, 0) for d in menu) if v.compatible]
    views.sort(key=lambda v: (abs(v.price - dish.price), -v.rating, v.id))
    return views[:MAX_SAFE_ALTERNATIVES]


async def guest_add_item(
    session: AsyncSession,
    guest_token: str,
    *,
    dish_id: str,
    quantity: int,
    now: datetime,
    code: str | None = None,
) -> GroupView:
    """Set how many of a dish the guest wants; 0 removes it.

    The same checks as add_to_cart, against the guest's own profile: the dish must be on
    the group restaurant's menu and the restaurant open, it must fit the guest's diet and
    allergens, the quantity is 0–20. Then the guest's subtotal must stay within the
    per-person cap, and the whole group within one cart's limits. A refusal changes nothing.
    """
    now = _aware(now)
    member, group = await _guest(session, guest_token, code=code, lock=True)
    if not _is_int(quantity):
        raise _invalid("quantity", "quantity must be a whole number.")
    check_quantity(quantity, minimum=0)
    if not _open_for_guests(group, now):
        raise _closed_error(group)
    wanted = dish_id.strip().upper() if isinstance(dish_id, str) else ""
    dish = await session.get(Dish, wanted) if wanted else None
    restaurant = await session.get(Restaurant, group.restaurant_id)
    if dish is None or dish.restaurant_id != group.restaurant_id:
        raise DomainError(
            "not_found",
            f"That dish is not on the menu of "
            f"{restaurant.name if restaurant else 'this group order'}.",
            details={"dish_id": wanted},
        )
    if restaurant is None or not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name if restaurant else 'The restaurant'} is closed now and cannot "
            "take orders.",
            details={"restaurant_id": group.restaurant_id},
        )

    rows = (
        await session.execute(
            select(GroupItem, Dish)
            .join(Dish, Dish.id == GroupItem.dish_id)
            .where(GroupItem.group_id == group.id)
            .execution_options(populate_existing=True)
        )
    ).all()
    existing = next((i for i, d in rows if i.member_id == member.id and d.id == dish.id), None)
    if quantity == 0:
        if existing is not None:
            await session.execute(delete(GroupItem).where(GroupItem.id == existing.id))
            await session.flush()
        return await _view(session, group, now, you=member.id)

    profile = guest_profile(member)
    if reasons := profile_reasons(dish, profile):
        alternatives = await _guest_alternatives(session, dish, profile)
        hint = (
            " Dishes from the same menu that fit you are listed in the details."
            if alternatives
            else " Nothing else on this menu fits your diet and allergens."
        )
        raise DomainError(
            reasons[0].code,
            f"{dish.name} cannot be added for you: {' '.join(r.detail for r in reasons)}{hint}",
            details={
                "dish_id": dish.id,
                "blocked_reasons": [r.model_dump() for r in reasons],
                "safe_alternatives": [v.model_dump() for v in alternatives],
            },
        )

    others = [(i, d) for i, d in rows if i is not existing]
    mine = sum(d.price * i.quantity for i, d in others if i.member_id == member.id)
    would_be = mine + dish.price * quantity
    if group.per_person_cap is not None and would_be > group.per_person_cap:
        current = mine + (dish.price * existing.quantity if existing else 0)
        raise group_cap_error(group.per_person_cap, current, would_be)
    if len(others) + 1 > MAX_CART_LINES:
        raise DomainError(
            "cart_limit_exceeded",
            f"The group order already holds {len(others)} dishes across its guests; one "
            f"cart holds at most {MAX_CART_LINES}.",
            details={"lines": len(others), "limit": MAX_CART_LINES},
        )
    total = sum(d.price * i.quantity for i, d in others) + dish.price * quantity + DELIVERY_FEE_INR
    if total > MAX_CART_TOTAL_INR:
        raise total_error(total)

    if existing is not None:
        existing.quantity = quantity
    else:
        session.add(
            GroupItem(
                id=new_id("gi"),
                group_id=group.id,
                member_id=member.id,
                dish_id=dish.id,
                quantity=quantity,
            )
        )
    await session.flush()
    return await _view(session, group, now, you=member.id)
