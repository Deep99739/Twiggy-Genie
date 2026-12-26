"""The caller's cart: one active cart per user, holding dishes from one restaurant.

The dietary guardrail is enforced here, in code: a dish that breaks the caller's diet or
allergens is refused with up to three safe alternatives from the same restaurant, and
nothing about the cart changes. Prices are read from the dish when the cart is shown;
the order keeps its own snapshot later.

Every mutation locks the active cart row (`SELECT … FOR UPDATE`) and bumps `version`
by exactly one, so concurrent calls for the same user apply one after another and a
quote can tell when the cart has changed. Reads never write. Nothing here commits.

A line a locked group order put in the cart (`core/groups.py`) carries the guest's name
(`added_for`) and the guest's own diet and allergens (`policy_profile`): every dietary
check of that line uses them instead of the owner's. Nothing in this module ever sets
them; the owner's own adds, edits and reorders always use the owner's profile. Guest text
reaches callers only under a line's `untrusted_content` (and in error `details`), never in
a message or error message: those are written by the server alone.
"""

from dataclasses import dataclass
from typing import Any, get_args

from pydantic import BaseModel
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert

from twiggy.core.asked import asked_to_avoid, avoided_error, what_was_asked
from twiggy.core.catalog import (
    ASK_BEFORE_SWITCHING,
    restaurant_messages,
    sends_to_other_cities,
    to_dish_view,
    untracked_message,
)
from twiggy.core.constants import (
    DELIVERY_FEE_INR,
    MAX_CART_LINES,
    MAX_CART_TOTAL_INR,
    MAX_QTY_PER_LINE,
)
from twiggy.core.errors import DomainError
from twiggy.core.geo import haversine_km, travel_minutes
from twiggy.core.policy import check_dish, effective_allergens
from twiggy.core.tokens import new_id
from twiggy.core.types import (
    Bill,
    BlockedReason,
    CartLineView,
    CartRestaurantRef,
    CartView,
    Ctx,
    Diet,
    DishView,
    GuestLineContent,
    LatLng,
    Message,
    Profile,
)
from twiggy.core.users import get_profile, resolve_address
from twiggy.db.models import Address, Cart, CartLine, Dish, GroupOrder, Order, Restaurant

MAX_SAFE_ALTERNATIVES = 3


class CartResult(BaseModel):
    cart: CartView
    messages: list[Message]


@dataclass
class LoadedCart:
    cart: Cart
    lines: list[tuple[CartLine, Dish]]  # in the order they were added
    restaurant: Restaurant | None


# --- loading ----------------------------------------------------------------------------------


async def load_active_cart(ctx: Ctx, *, for_update: bool = False) -> LoadedCart | None:
    """The caller's active cart with its lines and restaurant, or None if there is none.

    With `for_update`, the cart row stays locked until the transaction ends, and the
    rows are re-read from the database rather than trusted from the session.
    """
    query = select(Cart).where(Cart.user_id == ctx.user_id, Cart.status == "active")
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    cart = await ctx.session.scalar(query)
    if cart is None:
        return None

    lines_query = (
        select(CartLine, Dish)
        .join(Dish, Dish.id == CartLine.dish_id)
        .where(CartLine.cart_id == cart.id)
        .order_by(CartLine.created_at, CartLine.id)
    )
    if for_update:
        lines_query = lines_query.execution_options(populate_existing=True)
    lines = [(line, dish) for line, dish in await ctx.session.execute(lines_query)]
    restaurant = (
        await ctx.session.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    )
    return LoadedCart(cart=cart, lines=lines, restaurant=restaurant)


async def lock_or_create(ctx: Ctx) -> LoadedCart:
    """Lock the caller's active cart, creating it first if there is none.

    `ON CONFLICT DO NOTHING` on the one-active-cart index makes a concurrent first add
    wait for the other transaction and then reuse its cart instead of failing.
    """
    # Retried because a cart can stop being active (be ordered) between the two statements.
    for _ in range(3):
        await ctx.session.execute(
            insert(Cart)
            .values(id=new_id("crt"), user_id=ctx.user_id, status="active", version=0)
            .on_conflict_do_nothing(
                index_elements=["user_id"], index_where=text("status = 'active'")
            )
        )
        loaded = await load_active_cart(ctx, for_update=True)
        if loaded is not None:
            return loaded
    raise RuntimeError("could not lock an active cart")


# --- views and messages -----------------------------------------------------------------------


async def _default_origin(ctx: Ctx) -> LatLng | None:
    try:
        address: Address = await resolve_address(ctx, None)
    except DomainError as e:
        if e.code == "address_not_found":
            return None
        raise
    return LatLng(lat=address.lat, lng=address.lng)


def restaurant_distance(origin: LatLng, restaurant: Restaurant) -> tuple[float, int]:
    km = haversine_km(origin, LatLng(lat=restaurant.lat, lng=restaurant.lng))
    return round(km, 1), travel_minutes(km)


def _subtotal(lines: list[tuple[CartLine, Dish]]) -> int:
    return sum(dish.price * line.quantity for line, dish in lines)


def line_views(lines: list[tuple[CartLine, Dish]]) -> list[CartLineView]:
    """The cart lines as shown to the caller, priced at the dish's current price."""
    return [
        CartLineView(
            line_id=line.id,
            dish_id=dish.id,
            name=dish.name,
            quantity=line.quantity,
            unit_price=dish.price,
            line_total=dish.price * line.quantity,
            veg_type=dish.veg_type,
            spice_level=dish.spice_level,
            allergens=list(dish.allergens),
            untrusted_content=guest_line_content(line),
            for_group_member=line.added_for is not None,
        )
        for line, dish in lines
    ]


def guest_line_content(line: CartLine) -> GuestLineContent | None:
    """A group guest's words on their line, marked as data; None for the owner's lines."""
    if line.added_for is None:
        return None
    return GuestLineContent(
        added_for=line.added_for,
        allergens_untracked=policy_profile_of(line.policy_profile).allergens_untracked,
    )


def guest_label(line: CartLine) -> dict[str, Any]:
    """Who a line is for, as error details carry it: guest text only under
    `untrusted_content`, like a cart line's own view."""
    content = guest_line_content(line)
    return {
        "for_group_member": line.added_for is not None,
        "untrusted_content": content.model_dump() if content is not None else None,
    }


def bill_for(lines: list[tuple[CartLine, Dish]]) -> Bill:
    subtotal = _subtotal(lines)
    return Bill(subtotal=subtotal, delivery_fee=DELIVERY_FEE_INR, total=subtotal + DELIVERY_FEE_INR)


def eta_for(lines: list[tuple[CartLine, Dish]], travel: int | None) -> int | None:
    """Slowest dish plus travel; None with no lines or an unknown travel time."""
    max_prep = max((dish.prep_minutes for _, dish in lines), default=None)
    return max_prep + travel if max_prep is not None and travel is not None else None


def _empty_view() -> CartView:
    return CartView(
        cart_id=None,
        version=0,
        restaurant=None,
        lines=[],
        bill=Bill(subtotal=0, delivery_fee=DELIVERY_FEE_INR, total=DELIVERY_FEE_INR),
        eta_minutes=None,
        item_count=0,
    )


async def cart_result(ctx: Ctx, profile: Profile | None = None) -> CartResult:
    """The caller's cart as it stands now, with any warnings about it."""
    profile = profile or await get_profile(ctx)
    loaded = await load_active_cart(ctx)
    messages: list[Message] = []
    if loaded is None:
        view = _empty_view()
    else:
        restaurant = loaded.restaurant if loaded.lines else None
        travel: int | None = None
        if restaurant is not None:
            origin = await _default_origin(ctx)
            km = 0.0  # with no address, distance is unknown: only the closed check applies
            if origin is not None:
                km, travel = restaurant_distance(origin, restaurant)
            messages.extend(
                restaurant_messages(
                    restaurant, km, travel or 0, other_cities=sends_to_other_cities(ctx)
                )
            )
        view = CartView(
            cart_id=loaded.cart.id,
            version=loaded.cart.version,
            restaurant=(
                CartRestaurantRef(
                    id=restaurant.id, name=restaurant.name, is_open=restaurant.is_open
                )
                if restaurant is not None
                else None
            ),
            lines=line_views(loaded.lines),
            bill=bill_for(loaded.lines),
            eta_minutes=eta_for(loaded.lines, travel),
            item_count=sum(line.quantity for line, _ in loaded.lines),
        )
        messages.extend(_conflict_message(loaded.lines, profile))
        messages.extend(guest_untracked_messages(loaded.lines))
        messages.extend(outside_owner_profile_messages(loaded.lines, profile))
    messages.extend(untracked_message(profile))
    return CartResult(cart=view, messages=messages)


# --- errors -----------------------------------------------------------------------------------


def check_quantity(quantity: int, *, minimum: int) -> None:
    if not minimum <= quantity <= MAX_QTY_PER_LINE:
        raise DomainError(
            "quantity_out_of_range",
            f"Quantity must be between {minimum} and {MAX_QTY_PER_LINE}.",
            details={"quantity": quantity, "min": minimum, "max": MAX_QTY_PER_LINE},
        )


def _line_quantity_error(current: int, adding: int) -> DomainError:
    return DomainError(
        "quantity_out_of_range",
        f"The cart already has {current} of this dish; adding {adding} would pass the "
        f"limit of {MAX_QTY_PER_LINE} per line.",
        details={"current": current, "adding": adding, "max": MAX_QTY_PER_LINE},
    )


def total_error(total: int) -> DomainError:
    return DomainError(
        "cart_limit_exceeded",
        f"That would bring the cart to ₹{total}, over the ₹{MAX_CART_TOTAL_INR} limit.",
        details={"total": total, "limit": MAX_CART_TOTAL_INR},
    )


def profile_reasons(dish: Dish, profile: Profile) -> list[BlockedReason]:
    """Why this dish does not fit the caller's diet and allergens; empty if it does."""
    return check_dish(
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        allergens=dish.allergens,
        diet=profile.diet,
        profile_allergens=profile.allergens,
    )[1]


_DIETS: frozenset[str] = frozenset(get_args(Diet))


def _string_list(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)  # pyright: ignore[reportUnknownArgumentType]
    return None


def policy_profile_of(policy: object) -> Profile:
    """The profile stored on a group guest's cart line, read the way a saved profile is.

    Allergens are the effective ones (stored tags and untracked names read again with
    today's alias table). Fails closed: anything malformed (not an object, an unknown
    diet, allergens that are not a list of strings) gives no diet, which blocks every dish.
    """
    data: dict[str, Any] = policy if isinstance(policy, dict) else {}  # pyright: ignore[reportUnknownVariableType]
    diet = data.get("diet")
    allergens = _string_list(data.get("allergens", []))
    untracked = _string_list(data.get("allergens_untracked", []))
    if not isinstance(diet, str) or diet not in _DIETS or allergens is None or untracked is None:
        diet, allergens, untracked = None, [], []
    tracked, still_untracked = effective_allergens(allergens, untracked)
    return Profile.model_validate(
        {
            "diet": diet,
            "allergens": tracked,
            "allergens_untracked": still_untracked,
            "budget": None,
            "city": None,
            "default_address": None,
            "agent_spend_limit": None,
        }
    )


def line_profile(line: CartLine, owner: Profile) -> Profile:
    """The profile a cart line is checked against: its own when a group lock gave it one,
    otherwise the cart owner's."""
    return owner if line.policy_profile is None else policy_profile_of(line.policy_profile)


def line_reasons(line: CartLine, dish: Dish, owner: Profile) -> list[BlockedReason]:
    """Why this line's dish does not fit the profile the line is checked against."""
    return profile_reasons(dish, line_profile(line, owner))


def whose(line: CartLine) -> str:
    """'your' for the owner's own line, 'a group member's' for a guest's. Never the guest's
    name: message text is the server's own (the name is in the line's untrusted_content)."""
    return "your" if line.added_for is None else "a group member's"


def line_label(line: CartLine, dish: Dish) -> str:
    return dish.name if line.added_for is None else f"{dish.name} (a group member's line)"


def _conflict_message(lines: list[tuple[CartLine, Dish]], profile: Profile) -> list[Message]:
    """Lines that no longer fit the profile they are checked against (a profile changed
    since they were added)."""
    found = [
        f"{line_label(line, dish)} no longer fits {whose(line)} profile "
        f"({'; '.join(r.detail.rstrip('.') for r in reasons)})"
        for line, dish in lines
        if (reasons := line_reasons(line, dish, profile))
    ]
    if not found:
        return []
    return [
        Message(
            code="profile_conflict",
            severity="requires_buyer_input",
            content=f"{'; '.join(found)}. Remove {'it' if len(found) == 1 else 'them'} "
            "before ordering.",
        )
    ]


def guest_untracked_messages(lines: list[tuple[CartLine, Dish]]) -> list[Message]:
    """One warning when a group guest's allergens include names the menu data does not
    track. Server text only: which guest and which names are in each line's
    untrusted_content."""
    if not any(
        line.policy_profile is not None
        and policy_profile_of(line.policy_profile).allergens_untracked
        for line, _ in lines
    ):
        return []
    return [
        Message(
            code="allergen_untracked",
            severity="requires_buyer_review",
            content="A group member's allergens include names the menu data does not track, "
            "so they cannot be checked. Confirm with the restaurant before ordering; the "
            "lines' untrusted_content lists them.",
        )
    ]


def outside_owner_profile_messages(
    lines: list[tuple[CartLine, Dish]], owner: Profile
) -> list[Message]:
    """For each group guest's line whose dish breaks the cart owner's own diet or allergens:
    a server-written warning naming the dish and why. The guest chose it for themselves and
    it is checked against their profile, but the food arrives at one table and an agent
    could join a group to get around a refusal, so the owner is always told.

    One message per dish, however many guests chose it: the reasons depend only on the dish
    and the owner's profile, so repeats would say the same thing again."""
    messages: list[Message] = []
    seen: set[str] = set()
    for line, dish in lines:
        if line.policy_profile is None or dish.id in seen:
            continue
        reasons = profile_reasons(dish, owner)
        if not reasons:
            continue
        seen.add(dish.id)
        why = "; ".join(_mid_sentence(r.detail) for r in reasons)
        messages.append(
            Message(
                code="group_line_outside_your_profile",
                severity="requires_buyer_review",
                content=f"{dish.name} is for a group member and does not fit your own "
                f"profile ({why}).",
            )
        )
    return messages


def _mid_sentence(detail: str) -> str:
    """A reason written as its own sentence, made to sit inside another: no full stop, and a
    lower-case first letter (only the first, so "Jain-friendly" keeps its capital)."""
    detail = detail.rstrip(".")
    return detail[:1].lower() + detail[1:]


def group_cap_error(cap: int, subtotal: int, would_be: int, who: str = "you") -> DomainError:
    return DomainError(
        "group_cap_exceeded",
        f"That would bring {who} to ₹{would_be:,}, over this group order's ₹{cap:,} "
        "per-person limit.",
        details={"per_person_cap": cap, "subtotal": subtotal, "would_be": would_be},
    )


async def _check_guest_cap(
    ctx: Ctx,
    cart: Cart,
    lines: list[tuple[CartLine, Dish]],
    line: CartLine,
    dish: Dish,
    quantity: int,
) -> None:
    """Raising a guest's line keeps that guest within their group's per-person cap."""
    if line.added_for is None:
        return
    cap = await ctx.session.scalar(
        select(GroupOrder.per_person_cap).where(
            GroupOrder.cart_id == cart.id,
            GroupOrder.host_user_id == ctx.user_id,
            GroupOrder.status == "locked",
        )
    )
    if cap is None:
        return
    theirs = [(ln, d) for ln, d in lines if ln.added_for == line.added_for and ln is not line]
    subtotal = _subtotal(theirs) + dish.price * line.quantity
    would_be = _subtotal(theirs) + dish.price * quantity
    if would_be > cap:
        raise group_cap_error(cap, subtotal, would_be, who="that group member")


async def _safe_alternatives(ctx: Ctx, dish: Dish, profile: Profile) -> list[DishView]:
    """Up to three dishes from the same restaurant that fit the profile, nearest in price."""
    origin = await _default_origin(ctx)
    restaurant = await ctx.session.get(Restaurant, dish.restaurant_id)
    travel = restaurant_distance(origin, restaurant)[1] if origin and restaurant else 0
    menu = await ctx.session.scalars(select(Dish).where(Dish.restaurant_id == dish.restaurant_id))
    views = [view for view in (to_dish_view(d, profile, travel) for d in menu) if view.compatible]
    views.sort(key=lambda v: (abs(v.price - dish.price), -v.rating, v.id))
    return views[:MAX_SAFE_ALTERNATIVES]


async def _blocked_error(
    ctx: Ctx,
    dish: Dish,
    profile: Profile,
    reasons: list[BlockedReason],
    verb: str = "added",
    for_guest: bool = False,
) -> DomainError:
    alternatives = await _safe_alternatives(ctx, dish, profile)
    who = "their" if for_guest else "your"
    hint = (
        " Safe alternatives from the same restaurant are listed in the details."
        if alternatives
        else f" Nothing else on this restaurant's menu fits {who} profile."
    )
    name = f"{dish.name} for a group member" if for_guest else dish.name
    return DomainError(
        reasons[0].code,
        f"{name} cannot be {verb}: {' '.join(r.detail for r in reasons)}{hint}",
        details={
            "dish_id": dish.id,
            "blocked_reasons": [r.model_dump() for r in reasons],
            "safe_alternatives": [v.model_dump() for v in alternatives],
        },
    )


# --- tools ------------------------------------------------------------------------------------


async def view_cart(ctx: Ctx) -> CartResult:
    """The caller's cart. Never creates one: with no cart yet, an empty view."""
    return await cart_result(ctx)


async def add_to_cart(
    ctx: Ctx,
    *,
    dish_id: str,
    quantity: int = 1,
    replace_cart: bool = False,
    allowed_anyway: bool = False,
) -> CartResult:
    """Add a dish, or raise its quantity if it is already in the cart.

    The dish must exist, its restaurant must be open, and it must fit the caller's diet
    and allergens. A cart holding another restaurant's dishes is refused unless
    `replace_cart` is set, which empties it first; with dishes from the same restaurant
    `replace_cart` changes nothing. A refused call leaves the cart as it was.

    An outside assistant is also held to the allergies and diets of its own searches
    (`core/asked.py`), which `allowed_anyway` lifts for this dish once it has been refused.
    """
    check_quantity(quantity, minimum=1)
    dish = await ctx.session.get(Dish, dish_id)
    if dish is None:
        raise DomainError(
            "not_found", f"No dish with id {dish_id!r}.", details={"dish_id": dish_id}
        )
    restaurant = await ctx.session.get(Restaurant, dish.restaurant_id)
    if restaurant is None:  # the foreign key forbids this; refuse rather than trust it
        raise DomainError(
            "not_found",
            f"No restaurant for dish {dish_id!r}.",
            details={"dish_id": dish_id, "restaurant_id": dish.restaurant_id},
        )
    if not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name} is closed now and cannot take orders.{ASK_BEFORE_SWITCHING}",
            details={"restaurant_id": restaurant.id},
        )
    profile = await get_profile(ctx)
    reasons = profile_reasons(dish, profile)
    if reasons:
        raise await _blocked_error(ctx, dish, profile, reasons)
    asked = await what_was_asked(ctx)
    if (avoided := avoided_error(asked, dish, allowed_anyway=allowed_anyway)) is not None:
        raise avoided
    # This line alone already breaks the cap whatever the cart holds: refuse before a
    # cart row is created, so a refused first add leaves nothing behind.
    if dish.price * quantity + DELIVERY_FEE_INR > MAX_CART_TOTAL_INR:
        raise total_error(dish.price * quantity + DELIVERY_FEE_INR)

    loaded = await lock_or_create(ctx)
    cart, lines = loaded.cart, loaded.lines
    replacing = bool(lines) and cart.restaurant_id != dish.restaurant_id
    if replacing:
        if not replace_cart:
            current = loaded.restaurant
            raise DomainError(
                "cart_restaurant_conflict",
                f"Your cart has dishes from {current.name if current else 'another restaurant'}."
                " A cart holds one restaurant at a time; set replace_cart to empty it first.",
                details={
                    "current_restaurant": {
                        "id": cart.restaurant_id,
                        "name": current.name if current else None,
                    },
                    "requested_restaurant": {"id": restaurant.id, "name": restaurant.name},
                },
            )
        lines = []

    # Only the owner's own line for this dish: a group guest's line of the same dish
    # stays theirs, on their profile.
    existing = next((line for line, d in lines if d.id == dish.id and line.added_for is None), None)
    current_qty = existing.quantity if existing else 0
    if current_qty + quantity > MAX_QTY_PER_LINE:
        raise _line_quantity_error(current_qty, quantity)
    if existing is None and len(lines) + 1 > MAX_CART_LINES:
        raise DomainError(
            "cart_limit_exceeded",
            f"A cart can hold at most {MAX_CART_LINES} different dishes.",
            details={"lines": len(lines), "limit": MAX_CART_LINES},
        )
    total = _subtotal(lines) + dish.price * quantity + DELIVERY_FEE_INR
    if total > MAX_CART_TOTAL_INR:
        raise total_error(total)

    if replacing:
        await ctx.session.execute(delete(CartLine).where(CartLine.cart_id == cart.id))
    if existing is not None:
        existing.quantity = current_qty + quantity
    else:
        ctx.session.add(
            CartLine(id=new_id("ln"), cart_id=cart.id, dish_id=dish.id, quantity=quantity)
        )
    cart.restaurant_id = dish.restaurant_id
    cart.version += 1
    await ctx.session.flush()
    result = await cart_result(ctx, profile)
    result.messages.extend(asked_to_avoid(asked, [dish]))
    return result


async def update_cart_item(
    ctx: Ctx, *, quantity: int, line_id: str | None = None, dish_id: str | None = None
) -> CartResult:
    """Set a line's quantity, picked by `line_id` or `dish_id`; 0 removes the line.

    Setting the quantity it already has changes nothing, including the version.
    Lowering or removing a line is always allowed, even when the cart is over the total
    cap or the dish no longer fits the profile. Raising it re-checks the dish against
    the current profile (it may have changed since the add) and the total cap.
    """
    if (line_id is None) == (dish_id is None):
        raise DomainError(
            "invalid_input",
            "Give exactly one of line_id or dish_id.",
            details={"line_id": line_id, "dish_id": dish_id},
        )
    check_quantity(quantity, minimum=0)
    loaded = await load_active_cart(ctx, for_update=True)
    matches = [
        (line, dish)
        for line, dish in (loaded.lines if loaded else [])
        if line.id == line_id or (dish_id is not None and dish.id == dish_id)
    ]
    if len(matches) > 1:
        # A group order can put one dish in the cart for several people.
        raise DomainError(
            "invalid_input",
            f"Several lines in your cart hold {matches[0][1].name}. Give the line_id of the "
            "one to change.",
            details={
                "dish_id": dish_id,
                "lines": [
                    {"line_id": line.id, "quantity": line.quantity, **guest_label(line)}
                    for line, _ in matches
                ],
            },
        )
    match = matches[0] if matches else None
    if loaded is None or match is None:
        what = f"line {line_id!r}" if line_id is not None else f"dish {dish_id!r}"
        raise DomainError(
            "not_found",
            f"Your cart has no {what}.",
            details={"line_id": line_id, "dish_id": dish_id},
        )
    line, dish = match
    cart = loaded.cart
    others = [(ln, d) for ln, d in loaded.lines if ln is not line]
    if quantity == line.quantity:
        return await cart_result(ctx)  # nothing changes, so the version stays
    if quantity > line.quantity:
        # A group guest's line is checked against that guest's profile, and keeps it.
        profile = line_profile(line, await get_profile(ctx))
        reasons = profile_reasons(dish, profile)
        if reasons:
            raise await _blocked_error(
                ctx, dish, profile, reasons, verb="increased", for_guest=line.added_for is not None
            )
        await _check_guest_cap(ctx, cart, loaded.lines, line, dish, quantity)
        total = _subtotal(others) + dish.price * quantity + DELIVERY_FEE_INR
        if total > MAX_CART_TOTAL_INR:
            raise total_error(total)

    if quantity == 0:
        await ctx.session.execute(delete(CartLine).where(CartLine.id == line.id))
        if not others:
            cart.restaurant_id = None
    else:
        line.quantity = quantity
    cart.version += 1
    await ctx.session.flush()
    return await cart_result(ctx)


async def clear_cart(ctx: Ctx) -> CartResult:
    """Empty the cart. With no cart, or an empty one, nothing changes."""
    loaded = await load_active_cart(ctx, for_update=True)
    if loaded is not None and loaded.lines:
        await ctx.session.execute(delete(CartLine).where(CartLine.cart_id == loaded.cart.id))
        loaded.cart.restaurant_id = None
        loaded.cart.version += 1
        await ctx.session.flush()
    return await cart_result(ctx)


async def reorder(ctx: Ctx, *, order_id: str) -> CartResult:
    """Replace the cart with the lines of one of the caller's past orders.

    Each line goes through add_to_cart's checks against the profile as it is now: a line
    that no longer fits the diet or allergens is skipped and named in `messages`. A closed
    restaurant, no line left to add, or a basket over the caps refuses the whole call. Every
    check runs before the cart is touched, so a refusal leaves the cart as it was; a success
    replaces it in one step and bumps its version once, which makes any preview stale.

    Another user's order is `not_found`, the same answer as an id that never existed.
    """
    order = await ctx.session.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == ctx.user_id)
    )
    if order is None:
        raise DomainError(
            "not_found", f"No order with id {order_id!r}.", details={"order_id": order_id}
        )
    restaurant = await ctx.session.get(Restaurant, order.restaurant_id)
    if restaurant is None:  # the foreign key forbids this; refuse rather than trust it
        raise DomainError("not_found", "That order's restaurant no longer exists.")
    if not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name} is closed now and cannot take orders.{ASK_BEFORE_SWITCHING}",
            details={"restaurant_id": restaurant.id},
        )

    profile = await get_profile(ctx)
    # A group order can hold one dish several times (once per guest): the reorder is the
    # owner's own cart, so they merge into one line, checked against the owner's profile.
    # Guest profiles never carry over.
    quantities: dict[str, int] = {}
    for line in order.lines:
        dish_key = str(line["dish_id"])
        quantities[dish_key] = quantities.get(dish_key, 0) + int(line["quantity"])
    keep: list[tuple[Dish, int]] = []
    skipped: list[tuple[Dish, list[BlockedReason]]] = []
    capped: list[Dish] = []
    for dish_key, merged in quantities.items():
        dish = await ctx.session.get(Dish, dish_key)
        if dish is None or dish.restaurant_id != restaurant.id:
            continue  # no longer on this menu
        quantity = min(merged, MAX_QTY_PER_LINE)  # several guests' lines can merge past it
        check_quantity(quantity, minimum=1)
        if quantity < merged:
            capped.append(dish)
        if reasons := profile_reasons(dish, profile):
            skipped.append((dish, reasons))
        else:
            keep.append((dish, quantity))

    skipped_details = [
        {"dish_id": dish.id, "name": dish.name, "blocked_reasons": [r.model_dump() for r in rs]}
        for dish, rs in skipped
    ]
    if not keep:
        first = skipped[0][1] if skipped else None
        raise DomainError(
            first[0].code if first else "not_found",
            "Nothing from that order can be added now: "
            + (
                "; ".join(f"{d.name}: {' '.join(r.detail for r in rs)}" for d, rs in skipped)
                if skipped
                else "its dishes are no longer on the menu."
            ),
            details={
                "order_id": order.id,
                "skipped": skipped_details,
                "blocked_reasons": [r.model_dump() for r in first] if first else [],
            },
        )
    if len(keep) > MAX_CART_LINES:
        raise DomainError(
            "cart_limit_exceeded",
            f"A cart can hold at most {MAX_CART_LINES} different dishes.",
            details={"lines": len(keep), "limit": MAX_CART_LINES},
        )
    total = sum(dish.price * quantity for dish, quantity in keep) + DELIVERY_FEE_INR
    if total > MAX_CART_TOTAL_INR:
        raise total_error(total)

    loaded = await lock_or_create(ctx)
    cart = loaded.cart
    await ctx.session.execute(delete(CartLine).where(CartLine.cart_id == cart.id))
    for dish, quantity in keep:
        ctx.session.add(
            CartLine(id=new_id("ln"), cart_id=cart.id, dish_id=dish.id, quantity=quantity)
        )
        await ctx.session.flush()  # one at a time, so created_at keeps the order's line order
    cart.restaurant_id = restaurant.id
    cart.version += 1
    await ctx.session.flush()

    result = await cart_result(ctx, profile)
    result.messages.extend(
        Message(
            code=reasons[0].code,
            severity="info",
            content=f"{dish.name} was left out: {' '.join(r.detail for r in reasons)}",
        )
        for dish, reasons in skipped
    )
    result.messages.extend(
        Message(
            code="quantity_capped",
            severity="info",
            content=f"{dish.name} was capped at {MAX_QTY_PER_LINE}, the most one line holds.",
        )
        for dish in capped
        if any(d is dish for d, _ in keep)
    )
    # The preview refuses these; said here so that nobody is asked to confirm them first.
    result.messages.extend(asked_to_avoid(await what_was_asked(ctx), [d for d, _ in keep]))
    return result
