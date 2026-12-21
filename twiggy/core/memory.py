"""Memory of past orders: the user's usual, inferred from what they actually ordered.

The usual is the exact basket (dish ids with quantities) from one restaurant that the user
ordered at least twice among their last MEMORY_WINDOW orders that were not cancelled. Ties
go to the higher count, then to the basket ordered most recently. It is priced again at
today's prices (`total_now`), since the menu may have changed since.

Memory can be turned off per user (`profiles.memory_enabled`); then there is no usual.
Read only: nothing here writes or locks.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC

from pydantic import BaseModel
from sqlalchemy import select

from twiggy.core.constants import DELIVERY_FEE_INR
from twiggy.core.types import Ctx
from twiggy.db.models import Dish, Order, Restaurant
from twiggy.db.models import Profile as ProfileRow

MEMORY_WINDOW = 20  # the most recent non-cancelled orders the usual is looked for in
MIN_TIMES = 2  # a basket ordered once is not a habit


class UsualLine(BaseModel):
    dish_id: str
    name: str
    quantity: int


class Usual(BaseModel):
    order_id: str  # the latest order with this basket: what `reorder` takes
    restaurant_id: str
    restaurant_name: str
    lines: list[UsualLine]
    times_ordered: int
    last_ordered_at: str
    total_now: int


type BasketKey = tuple[str, tuple[tuple[str, int], ...]]


@dataclass
class _Group:
    orders: list[Order] = field(default_factory=list[Order])  # newest first


def basket_key(order: Order) -> BasketKey:
    """The restaurant and the dishes with their quantities, whatever order they were added."""
    quantities: dict[str, int] = {}
    for line in order.lines:
        dish_id = str(line["dish_id"])
        quantities[dish_id] = quantities.get(dish_id, 0) + int(line["quantity"])
    return order.restaurant_id, tuple(sorted(quantities.items()))


async def memory_enabled(ctx: Ctx) -> bool:
    enabled = await ctx.session.scalar(
        select(ProfileRow.memory_enabled).where(ProfileRow.user_id == ctx.user_id)
    )
    return bool(enabled)


async def _recent_orders(ctx: Ctx) -> Sequence[Order]:
    return (
        await ctx.session.scalars(
            select(Order)
            .where(Order.user_id == ctx.user_id, Order.cancelled_at.is_(None))
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .limit(MEMORY_WINDOW)
        )
    ).all()


async def compute_usual(ctx: Ctx, *, restaurant: str | None = None) -> Usual | None:
    """The caller's usual order, or None if there is none or memory is off.

    `restaurant` keeps only restaurants whose name contains it, ignoring case; blank means
    no filter.
    """
    if not await memory_enabled(ctx):
        return None
    orders = await _recent_orders(ctx)
    if not orders:
        return None

    names = {
        r.id: r.name
        for r in await ctx.session.scalars(
            select(Restaurant).where(Restaurant.id.in_({o.restaurant_id for o in orders}))
        )
    }
    wanted = restaurant.strip().casefold() if restaurant else ""

    groups: dict[BasketKey, _Group] = {}
    for order in orders:  # newest first, so each group's first order is its latest
        if wanted and wanted not in names.get(order.restaurant_id, "").casefold():
            continue
        groups.setdefault(basket_key(order), _Group()).orders.append(order)

    habits = [g for g in groups.values() if len(g.orders) >= MIN_TIMES]
    if not habits:
        return None
    # More times first, then the most recent latest order (`orders` is newest first).
    rank = {order.id: i for i, order in enumerate(orders)}
    best = min(habits, key=lambda g: (-len(g.orders), rank[g.orders[0].id]))
    return await _usual(ctx, best, names)


async def _usual(ctx: Ctx, group: _Group, names: dict[str, str]) -> Usual:
    latest = group.orders[0]
    dish_ids = [str(line["dish_id"]) for line in latest.lines]
    dishes = {d.id: d for d in await ctx.session.scalars(select(Dish).where(Dish.id.in_(dish_ids)))}
    lines: list[UsualLine] = []
    subtotal = 0
    for line in latest.lines:
        dish = dishes.get(str(line["dish_id"]))
        quantity = int(line["quantity"])
        # Today's name and price; the order's own snapshot if the dish is gone.
        name = dish.name if dish is not None else str(line["name"])
        price = dish.price if dish is not None else int(line["unit_price"])
        lines.append(UsualLine(dish_id=str(line["dish_id"]), name=name, quantity=quantity))
        subtotal += price * quantity
    return Usual(
        order_id=latest.id,
        restaurant_id=latest.restaurant_id,
        restaurant_name=names.get(latest.restaurant_id, latest.restaurant_id),
        lines=lines,
        times_ordered=len(group.orders),
        last_ordered_at=latest.placed_at.astimezone(UTC).isoformat(),
        total_now=subtotal + DELIVERY_FEE_INR,
    )
