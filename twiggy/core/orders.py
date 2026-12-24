"""Placing, tracking and cancelling orders.

`place_order` never creates an order without a confirmation id that this user got from
`preview_order` within the last ten minutes, for exactly the cart and prices that are
there now. It runs the spec's ten checks in order and stops at the first failure.

Locks are always taken cart first, then quote, the same order `preview_order` takes
them, so a preview and a placement for one user queue behind each other instead of
deadlocking. Two placements with the same id also queue: the second sees the quote
already consumed and returns the first one's order with `already_placed`.

Orders keep their own snapshot of lines, prices and address, and how the user's yes reached
us (`approved_by`). That comes from who is calling (`ctx.via`), the quote's own approval and
the MCP layer's word that the client's form was ticked: nothing a tool's caller sends says it.
Nothing here commits; the budget challenge raises with `persist=True` so the caller commits it.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import BaseModel
from sqlalchemy import select, update

from twiggy.config import get_settings
from twiggy.core.asked import avoided_in_cart_error, what_was_asked
from twiggy.core.cart import (
    LoadedCart,
    guest_line_content,
    load_active_cart,
    restaurant_distance,
    total_error,
)
from twiggy.core.constants import MAX_CART_TOTAL_INR, REASK_THRESHOLD_INR
from twiggy.core.errors import DomainError
from twiggy.core.groups import group_order_cancelled, group_order_placed
from twiggy.core.lifecycle import build_schedule, status_at, timeline
from twiggy.core.memory import Usual, compute_usual
from twiggy.core.quotes import (
    AckReason,
    ack_reasons_for,
    approval_url,
    build_quote_input,
    compute_address_hash,
    compute_quote_hash,
    profile_conflict_error,
    spend_limit_error,
)
from twiggy.core.tokens import new_id
from twiggy.core.types import (
    AddressView,
    ApprovedBy,
    Bill,
    CartLineView,
    Ctx,
    LatLng,
    Message,
    OrderStatus,
    OrderSummary,
    OrderView,
    Profile,
    RestaurantRef,
)
from twiggy.core.users import get_profile, resolve_address
from twiggy.db.models import Address, Order, Quote, Restaurant

CANCELLABLE: frozenset[OrderStatus] = frozenset({"PLACED", "ACCEPTED", "PREPARING"})
TERMINAL: frozenset[OrderStatus] = frozenset({"DELIVERED", "CANCELLED"})
POLL_AFTER_SECONDS = 5
MAX_LIST_LIMIT = 20


class PlaceResult(BaseModel):
    order: OrderView
    already_placed: bool
    messages: list[Message]


class OrderResult(BaseModel):
    order: OrderView
    messages: list[Message]


class OrdersResult(BaseModel):
    orders: list[OrderSummary]
    usual: Usual | None = None
    messages: list[Message]


def _now(ctx: Ctx) -> datetime:
    now = ctx.now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("ctx.now() must return a timezone-aware datetime")
    return now


# --- views ------------------------------------------------------------------------------------


def order_line_view(line: dict[str, Any]) -> CartLineView:
    """A stored order line. `for_group_member` is stored since it was added; for an order
    placed before that, a line with a guest's words on it is a group member's."""
    marked = line.get("for_group_member") is True or line.get("untrusted_content") is not None
    return CartLineView.model_validate({**line, "for_group_member": marked})


async def _order_view(ctx: Ctx, order: Order, now: datetime) -> OrderView:
    status = status_at(order.schedule, order.cancelled_at, now)
    restaurant = await ctx.session.get(Restaurant, order.restaurant_id)
    address = order.address
    return OrderView(
        order_id=order.id,
        status=status,
        restaurant=RestaurantRef(
            id=order.restaurant_id, name=restaurant.name if restaurant else order.restaurant_id
        ),
        lines=[order_line_view(line) for line in order.lines],
        bill=Bill(subtotal=order.subtotal, delivery_fee=order.delivery_fee, total=order.total),
        deliver_to=AddressView(
            address_id=address["address_id"],
            label=address["label"],
            line=address["line"],
            city=address["city"],
        ),
        placed_at=order.placed_at.astimezone(UTC).isoformat(),
        eta_minutes=order.prep_minutes + order.travel_minutes,
        estimated_delivery_at=order.schedule["DELIVERED"],
        timeline=timeline(order.schedule, order.cancelled_at, now),
        cancellable=status in CANCELLABLE,
        poll_after_seconds=None if status in TERMINAL else POLL_AFTER_SECONDS,
        # Validated against the Literal by the model; the CHECK keeps the column to those.
        approved_by=cast(ApprovedBy | None, order.approved_by),
    )


async def _order_summary(ctx: Ctx, order: Order, now: datetime) -> OrderSummary:
    restaurant = await ctx.session.get(Restaurant, order.restaurant_id)
    return OrderSummary(
        order_id=order.id,
        status=status_at(order.schedule, order.cancelled_at, now),
        restaurant=RestaurantRef(
            id=order.restaurant_id, name=restaurant.name if restaurant else order.restaurant_id
        ),
        lines=[order_line_view(line) for line in order.lines],
        total=order.total,
        placed_at=order.placed_at.astimezone(UTC).isoformat(),
    )


# --- place_order: the checks ------------------------------------------------------------------


def _invalid() -> DomainError:
    # The same answer for a made-up id and another user's id: never reveal which.
    return DomainError(
        "confirmation_invalid",
        "That confirmation id is not valid. Call preview_order, show the user the preview, "
        "and use the confirmation_id it returns once they say yes.",
    )


async def lock_quote(ctx: Ctx, confirmation_id: object) -> Quote | None:
    if not isinstance(confirmation_id, str) or not confirmation_id:
        return None
    return await ctx.session.scalar(
        select(Quote)
        .where(Quote.id == confirmation_id, Quote.user_id == ctx.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _check_usable(quote: Quote, now: datetime) -> None:
    """Checks 3 and 4: the quote is still the live one and has not expired."""
    if quote.status == "superseded":
        raise DomainError(
            "confirmation_superseded",
            "A newer preview replaced this confirmation. Use the confirmation_id from the "
            "latest preview_order.",
        )
    if quote.status != "active":
        raise _invalid()
    if now >= quote.expires_at:
        raise DomainError(
            "confirmation_expired",
            "This confirmation has expired. Call preview_order again and show the user the "
            "new preview.",
            details={"expires_at": quote.expires_at.astimezone(UTC).isoformat()},
        )


def _stale(reason: str) -> DomainError:
    if reason == "address_changed":
        message = (
            "The delivery address changed after the preview. Call preview_order again and "
            "show the user where the order will go."
        )
    else:
        message = (
            "The cart or its prices changed after the preview. Call preview_order again and "
            "show the user the new total."
        )
    return DomainError("quote_stale", message, details={"reason": reason})


async def _check_fresh(ctx: Ctx, quote: Quote, loaded: LoadedCart | None) -> tuple[Address, int]:
    """Check 5: the cart, its prices and the address (its id and contents) are exactly
    what was previewed.

    Returns the delivery address and the total.
    """
    if (
        loaded is None
        or loaded.cart.id != quote.cart_id
        or loaded.cart.version != quote.cart_version
    ):
        raise _stale("cart_changed")
    if not loaded.lines or loaded.cart.restaurant_id is None:
        raise _stale("cart_changed")
    try:
        address = await resolve_address(ctx, quote.address_id)
    except DomainError as e:
        if e.code == "address_not_found":
            raise _stale("address_changed") from None
        raise
    quote_input = build_quote_input(ctx, loaded, address)
    if compute_quote_hash(quote_input) != quote.quote_hash:
        moved = quote.address_hash != compute_address_hash(quote_input.address)
        raise _stale("address_changed" if moved else "prices_changed")
    if quote_input.total > MAX_CART_TOTAL_INR:
        raise total_error(quote_input.total)
    return address, quote_input.total


@dataclass(frozen=True)
class Placeable:
    """A quote that passed checks 3 to 7, with what those checks read."""

    loaded: LoadedCart
    restaurant: Restaurant
    address: Address
    total: int
    profile: Profile


async def check_placeable(
    ctx: Ctx, quote: Quote, loaded: LoadedCart | None, now: datetime
) -> Placeable:
    """Checks 3 to 7 of `place_order`, for an unused quote of the caller's. The approval page
    runs the same ones, so what the user approves there is what can be placed."""
    _check_usable(quote, now)
    address, total = await _check_fresh(ctx, quote, loaded)
    assert loaded is not None  # _check_fresh refuses a missing cart

    restaurant = loaded.restaurant
    if restaurant is None or not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name if restaurant else 'The restaurant'} is closed now and cannot "
            "take orders.",
            details={"restaurant_id": loaded.cart.restaurant_id},
        )
    profile = await get_profile(ctx)
    if (conflict := profile_conflict_error(loaded, profile)) is not None:
        raise conflict
    # Lowering the limit supersedes previews above it; this holds even if that is missed.
    if (limit_error := spend_limit_error(total, profile.agent_spend_limit)) is not None:
        raise limit_error
    return Placeable(loaded, restaurant, address, total, profile)


def _approval_required(quote: Quote, acknowledged_total: int | None) -> DomainError:
    url = approval_url(quote.id)
    again = f"confirmation_id={quote.id}"
    if acknowledged_total is not None:
        again += f" and acknowledged_total={acknowledged_total}"
    return DomainError(
        "approval_required",
        f"Nothing is ordered yet: this user approves orders on Twiggy. Ask them to open {url} "
        f"and approve this order there. Once they say they have, call place_order with {again}.",
        severity="requires_buyer_input",
        details={
            "approval_url": url,
            "confirmation_id": quote.id,
            "expires_at": quote.expires_at.astimezone(UTC).isoformat(),
        },
    )


def _approved_by(ctx: Ctx, quote: Quote, form_confirmed: bool) -> ApprovedBy:
    if ctx.via != "agent":
        return ctx.via
    if quote.approved_at is not None:
        return "site"
    return "form" if form_confirmed else "assistant"


def _ack_reasons(quote: Quote, total: int, budget: int | None) -> list[AckReason]:
    """The quote's reasons, plus any the current profile adds (a budget lowered since)."""
    current = set(ack_reasons_for(total, budget))
    stored = set(quote.ack_reasons) if quote.requires_ack else set()
    order: list[AckReason] = ["above_2000", "above_profile_budget"]
    return [r for r in order if r in current | stored]


def _challenge(total: int, reasons: list[AckReason], budget: int | None) -> DomainError:
    limits = []
    if "above_2000" in reasons:
        limits.append(f"₹{REASK_THRESHOLD_INR:,}")
    if "above_profile_budget" in reasons:
        limits.append(f"the user's ₹{budget:,} budget" if budget is not None else "their budget")
    return DomainError(
        "budget_ack_required",
        f"Nothing is ordered yet. ₹{total:,} is above {' and '.join(limits)}, so the user must "
        "say yes a second time; the yes you have was to the preview. End your turn now by asking "
        f"them: 'This comes to ₹{total:,}. Are you sure?' Only when their next message says yes, "
        f"call place_order again with acknowledged_total={total}.",
        severity="requires_buyer_input",
        details={"total": total, "reasons": list(reasons)},
        persist=True,
    )


def _acknowledged(value: object, total: int) -> bool:
    # bool is an int subclass; True must never stand in for a rupee amount.
    return isinstance(value, int) and not isinstance(value, bool) and value == total


async def _replay(ctx: Ctx, quote: Quote, now: datetime) -> PlaceResult:
    """Check 2: the id was already used; return what it placed and create nothing."""
    order = await ctx.session.scalar(
        select(Order)
        .where(Order.quote_id == quote.id, Order.user_id == ctx.user_id)
        .execution_options(populate_existing=True)
    )
    if order is None:  # consumed and inserted in one transaction, so this cannot happen
        raise RuntimeError(f"quote {quote.id} is consumed but has no order")
    return PlaceResult(
        order=await _order_view(ctx, order, now),
        already_placed=True,
        messages=[
            Message(
                code="already_placed",
                severity="info",
                content="This confirmation was already used. This is the order it placed; "
                "nothing new was ordered.",
            )
        ],
    )


# --- tools ------------------------------------------------------------------------------------


async def place_order(
    ctx: Ctx,
    *,
    confirmation_id: str,
    acknowledged_total: int | None = None,
    form_confirmed: bool = False,
) -> PlaceResult:
    """Place the order a preview confirmed, after the spec's ten checks, in order.

    1. invalid id  2. replay if consumed  3. superseded  4. expired  5. stale cart,
    prices or address (and the total cap)  6. restaurant closed  7. profile conflict,
    then the agent spend limit (`over_spend_limit`)  8. first budget challenge
    9. acknowledged total mismatch, then a dish the assistant has since been asked to leave
    out (`asked_to_avoid`), then `approval_required` when an outside assistant is
    calling, the user approves orders on Twiggy and has not approved this quote there
    10. consume and create.

    `form_confirmed` is the MCP layer's word that the user ticked the confirmation form in
    their client. It is not a tool input, so a model cannot claim it.
    """
    now = _now(ctx)
    # Cart first, then quote: the lock order preview_order uses.
    loaded = await load_active_cart(ctx, for_update=True)
    quote = await lock_quote(ctx, confirmation_id)
    if quote is None:
        raise _invalid()
    if quote.status == "consumed":
        return await _replay(ctx, quote, now)
    checked = await check_placeable(ctx, quote, loaded, now)
    loaded, restaurant, address = checked.loaded, checked.restaurant, checked.address
    total, profile = checked.total, checked.profile

    reasons = _ack_reasons(quote, total, profile.budget)
    if reasons:
        if quote.ack_challenged_at is None:
            # Always once, even if acknowledged_total was sent: the agent must go back
            # to the user. The caller commits this so the next call can proceed.
            quote.ack_challenged_at = now
            await ctx.session.flush()
            raise _challenge(total, reasons, profile.budget)
        if not _acknowledged(acknowledged_total, total):
            raise DomainError(
                "budget_ack_mismatch",
                f"The total is ₹{total:,}. Confirm this exact amount with the user, then "
                f"call place_order with acknowledged_total={total}.",
                severity="requires_buyer_input",
                details={"expected_total": total},
            )
    if ctx.via == "agent" and quote.approved_at is None:
        # An allergy named after the preview. One they approved on Twiggy, they saw themselves.
        own_dishes = [dish for line, dish in loaded.lines if line.added_for is None]
        if (avoided := avoided_in_cart_error(await what_was_asked(ctx), own_dishes)) is not None:
            raise avoided
    if ctx.via == "agent" and profile.approve_on_site and quote.approved_at is None:
        raise _approval_required(quote, acknowledged_total if reasons else None)

    order_id = new_id("ord")
    consumed = await ctx.session.scalar(
        update(Quote)
        .where(Quote.id == quote.id, Quote.status == "active")
        .values(status="consumed", order_id=order_id)
        .returning(Quote.id)
    )
    if consumed is None:  # unreachable while the row lock is held; re-read to be safe
        quote = await lock_quote(ctx, quote.id)
        if quote is None:
            raise _invalid()
        if quote.status == "consumed":
            return await _replay(ctx, quote, now)
        _check_usable(quote, now)
        raise _invalid()

    prep = max(dish.prep_minutes for _, dish in loaded.lines)
    travel = restaurant_distance(LatLng(lat=address.lat, lng=address.lng), restaurant)[1]
    lines: list[dict[str, Any]] = [
        {
            "line_id": line.id,
            "dish_id": dish.id,
            "name": dish.name,
            "quantity": line.quantity,
            "unit_price": dish.price,
            "line_total": dish.price * line.quantity,
            "veg_type": dish.veg_type,
            "spice_level": dish.spice_level,
            "allergens": list(dish.allergens),
            "untrusted_content": (
                content.model_dump() if (content := guest_line_content(line)) else None
            ),
            "for_group_member": line.added_for is not None,
        }
        for line, dish in loaded.lines
    ]
    subtotal = sum(line["line_total"] for line in lines)
    order = Order(
        id=order_id,
        user_id=ctx.user_id,
        restaurant_id=restaurant.id,
        lines=lines,
        address={
            "address_id": address.id,
            "label": address.label,
            "line": address.line,
            "city": address.city,
            "lat": address.lat,
            "lng": address.lng,
        },
        subtotal=subtotal,
        delivery_fee=total - subtotal,
        total=total,
        prep_minutes=prep,
        travel_minutes=travel,
        placed_at=now,
        schedule=build_schedule(now, prep, travel, get_settings().ORDER_SIM_SECONDS_PER_MINUTE),
        cancelled_at=None,
        quote_id=quote.id,
        approved_by=_approved_by(ctx, quote, form_confirmed),
    )
    ctx.session.add(order)
    loaded.cart.status = "ordered"  # the next add creates a fresh cart
    await ctx.session.flush()
    # In this transaction: a group locked into this cart is now ordered (or, if the host
    # emptied its lines out first, cancelled).
    await group_order_placed(
        ctx,
        cart_id=loaded.cart.id,
        order_id=order_id,
        has_group_lines=any(line.added_for is not None for line, _ in loaded.lines),
    )
    return PlaceResult(order=await _order_view(ctx, order, now), already_placed=False, messages=[])


def _not_found(order_id: str | None) -> DomainError:
    if order_id is None:
        return DomainError("not_found", "You have no orders yet.")
    return DomainError(
        "not_found", f"No order with id {order_id!r}.", details={"order_id": order_id}
    )


async def track_order(ctx: Ctx, *, order_id: str | None = None) -> OrderResult:
    """One of the caller's orders as it stands now; by default the most recent."""
    now = _now(ctx)
    query = select(Order).where(Order.user_id == ctx.user_id)
    if order_id is None:
        query = query.order_by(Order.placed_at.desc(), Order.id.desc()).limit(1)
    else:
        query = query.where(Order.id == order_id)
    order = await ctx.session.scalar(query.execution_options(populate_existing=True))
    if order is None:
        raise _not_found(order_id)
    return OrderResult(order=await _order_view(ctx, order, now), messages=[])


async def cancel_order(ctx: Ctx, *, order_id: str) -> OrderResult:
    """Cancel one of the caller's orders while it is PLACED, ACCEPTED or PREPARING.

    Cancelling an already cancelled order changes nothing and says so.
    """
    now = _now(ctx)
    order = await ctx.session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == ctx.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise _not_found(order_id)
    if order.cancelled_at is not None:
        return OrderResult(
            order=await _order_view(ctx, order, now),
            messages=[
                Message(
                    code="already_cancelled",
                    severity="info",
                    content="This order was already cancelled.",
                )
            ],
        )
    status = status_at(order.schedule, None, now)
    if status not in CANCELLABLE:
        raise DomainError(
            "cancel_not_allowed",
            f"This order is {status.replace('_', ' ').lower()} and can no longer be "
            "cancelled. Orders can be cancelled until they are out for delivery.",
            severity="unrecoverable",
            details={"order_id": order.id, "status": status},
        )
    order.cancelled_at = now
    await ctx.session.flush()
    await group_order_cancelled(ctx, order_id=order.id)
    return OrderResult(order=await _order_view(ctx, order, now), messages=[])


NO_PAST_ORDERS = Message(
    code="no_past_orders",
    severity="info",
    content="There are no past orders. If the user asked for the same again or their usual, "
    "say so and ask what they would like: do not guess.",
)


async def list_orders(ctx: Ctx, *, limit: int = 5, restaurant: str | None = None) -> OrdersResult:
    """The caller's most recent orders, newest first, and their usual order (memory).

    `restaurant` keeps only restaurants whose name contains it, ignoring case.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIST_LIMIT:
        raise DomainError(
            "invalid_input",
            f"limit must be a whole number from 1 to {MAX_LIST_LIMIT}.",
            details={"field": "limit", "min": 1, "max": MAX_LIST_LIMIT},
        )
    now = _now(ctx)
    query = select(Order).where(Order.user_id == ctx.user_id)
    name = restaurant.strip() if restaurant else ""
    if name:
        query = query.join(Restaurant, Restaurant.id == Order.restaurant_id).where(
            Restaurant.name.icontains(name, autoescape=True)
        )
    orders = await ctx.session.scalars(
        query.order_by(Order.placed_at.desc(), Order.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    found = [await _order_summary(ctx, order, now) for order in orders]
    return OrdersResult(
        orders=found,
        usual=await compute_usual(ctx, restaurant=name or None),
        messages=[] if found or name else [NO_PAST_ORDERS],
    )
