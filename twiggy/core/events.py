"""What the live stream (/api/events) watches: a cheap snapshot of the caller's cart and
recent orders, what changed between two snapshots, and the server views to send for it.

The snapshot is three small reads: the active cart's id and version, its item count, and
the status of each order placed in the last six hours (computed from the clock, like
every order read). A change is a new cart id or version, or an order whose status is new
or different. The snapshot also says when the next status is due, so the stream can sleep
until then. The events carry the same `CartView` and `OrderView` the tools return, so
whatever shows them shows server data. Reads only; nothing here writes or commits.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from twiggy.core.cart import view_cart
from twiggy.core.errors import DomainError
from twiggy.core.lifecycle import next_change_at, status_at
from twiggy.core.orders import track_order
from twiggy.core.types import Ctx, OrderStatus
from twiggy.db.models import Cart, CartLine, Order

RECENT_ORDERS = timedelta(hours=6)
MAX_RECENT_ORDERS = 20

CART_EVENT = "cart"
ORDER_EVENT = "order"


@dataclass(frozen=True)
class LiveSnapshot:
    cart_id: str | None  # None with no active cart (none yet, or the last one was ordered)
    cart_version: int
    cart_item_count: int
    orders: list[tuple[str, OrderStatus]]  # (order_id, status), newest first
    # When the first of those statuses changes by itself; None if none will.
    next_change: datetime | None = None


@dataclass(frozen=True)
class LiveChanges:
    cart: bool
    order_ids: list[str]  # in snapshot order


async def live_snapshot(ctx: Ctx) -> LiveSnapshot:
    """The caller's active cart version and item count, and their recent orders' statuses."""
    now = ctx.now()
    cart = (
        await ctx.session.execute(
            select(Cart.id, Cart.version).where(
                Cart.user_id == ctx.user_id, Cart.status == "active"
            )
        )
    ).first()
    count = 0
    if cart is not None:
        count = (
            await ctx.session.scalar(
                select(func.coalesce(func.sum(CartLine.quantity), 0)).where(
                    CartLine.cart_id == cart.id
                )
            )
            or 0
        )
    rows = (
        await ctx.session.execute(
            select(Order.id, Order.schedule, Order.cancelled_at)
            .where(Order.user_id == ctx.user_id, Order.placed_at > now - RECENT_ORDERS)
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(MAX_RECENT_ORDERS)
        )
    ).all()
    changes = [next_change_at(row.schedule, row.cancelled_at, now) for row in rows]
    return LiveSnapshot(
        cart_id=cart.id if cart is not None else None,
        cart_version=cart.version if cart is not None else 0,
        cart_item_count=int(count),
        orders=[(row.id, status_at(row.schedule, row.cancelled_at, now)) for row in rows],
        next_change=min((at for at in changes if at is not None), default=None),
    )


def live_changes(before: LiveSnapshot | None, after: LiveSnapshot) -> LiveChanges:
    """What to send for `after`: everything when there is no `before` (a new stream)."""
    if before is None:
        return LiveChanges(cart=True, order_ids=[order_id for order_id, _ in after.orders])
    cart = (before.cart_id, before.cart_version) != (after.cart_id, after.cart_version)
    known = dict(before.orders)
    return LiveChanges(
        cart=cart,
        order_ids=[order_id for order_id, status in after.orders if known.get(order_id) != status],
    )


async def live_events(
    ctx: Ctx, before: LiveSnapshot | None
) -> tuple[LiveSnapshot, list[tuple[str, dict[str, Any]]]]:
    """The snapshot now, and the (event name, data) pairs that bring a client up to it."""
    after = await live_snapshot(ctx)
    changes = live_changes(before, after)
    events: list[tuple[str, dict[str, Any]]] = []
    if changes.cart:
        events.append((CART_EVENT, (await view_cart(ctx)).cart.model_dump(mode="json")))
    for order_id in reversed(changes.order_ids):  # oldest first
        try:
            order = (await track_order(ctx, order_id=order_id)).order
        except DomainError:
            continue  # gone since the snapshot
        events.append((ORDER_EVENT, order.model_dump(mode="json")))
    return after, events
