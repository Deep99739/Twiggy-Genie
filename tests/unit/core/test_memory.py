"""The usual order: the same basket from the same restaurant, at least twice, in recent orders."""

from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core.cart import add_to_cart
from twiggy.core.constants import DELIVERY_FEE_INR
from twiggy.core.memory import MEMORY_WINDOW, Usual, compute_usual
from twiggy.core.orders import cancel_order, place_order
from twiggy.core.quotes import preview_order
from twiggy.core.types import Ctx
from twiggy.db.models import Dish
from twiggy.db.models import Profile as ProfileRow

# A veg, peanut-allergic Bengaluru user can order all of these.
DOSA = "D0001"  # Mysore Masala Dosa, ₹343, R001 Chaat Hub 1
IDLI = "D0005"  # Idli Sambar, ₹286, R001
CUSTARD = "D0153"  # Fruit Custard, ₹148, R007 Dosa Junction 7

Basket = list[tuple[str, int]]
OrderBasket = Callable[[Basket], Awaitable[str]]


@pytest.fixture
def order_basket(veg: Ctx, clock: Clock) -> OrderBasket:
    """`await order_basket([(dish_id, quantity), ...])`: place that basket as `veg`, a minute
    after the previous one, and return the order id."""

    async def _order(basket: Basket) -> str:
        clock.advance(60)  # before, not after: the latest order can still be cancelled
        for dish_id, quantity in basket:
            await add_to_cart(veg, dish_id=dish_id, quantity=quantity)
        preview = await preview_order(veg)
        placed = await place_order(veg, confirmation_id=preview.confirmation_id)
        return placed.order.order_id

    return _order


async def _memory(ctx: Ctx, enabled: bool) -> None:
    row = await ctx.session.get(ProfileRow, ctx.user_id)
    assert row is not None
    row.memory_enabled = enabled
    await ctx.session.flush()


async def test_needs_the_same_basket_twice(veg: Ctx, order_basket: OrderBasket):
    first = await order_basket([(DOSA, 1), (IDLI, 2)])
    assert await compute_usual(veg) is None

    # Same dishes and quantities, added in another order: the same basket.
    second = await order_basket([(IDLI, 2), (DOSA, 1)])
    usual = await compute_usual(veg)
    assert isinstance(usual, Usual)
    assert usual.times_ordered == 2
    assert usual.restaurant_id == "R001" and usual.restaurant_name == "Chaat Hub 1"
    assert usual.order_id == second and usual.order_id != first
    assert {(line.dish_id, line.quantity) for line in usual.lines} == {(DOSA, 1), (IDLI, 2)}
    assert {line.name for line in usual.lines} == {"Mysore Masala Dosa", "Idli Sambar"}
    assert usual.total_now == 343 + 2 * 286 + DELIVERY_FEE_INR
    assert usual.last_ordered_at.endswith("+00:00")


async def test_a_different_quantity_is_a_different_basket(veg: Ctx, order_basket: OrderBasket):
    await order_basket([(DOSA, 1)])
    await order_basket([(DOSA, 2)])
    assert await compute_usual(veg) is None


async def test_prefers_count_then_recency(veg: Ctx, order_basket: OrderBasket):
    # Dosa three times, custard twice but more recently: the count wins.
    for _ in range(3):
        await order_basket([(DOSA, 1)])
    await order_basket([(CUSTARD, 1)])
    await order_basket([(CUSTARD, 1)])
    usual = await compute_usual(veg)
    assert usual is not None and usual.lines[0].dish_id == DOSA and usual.times_ordered == 3

    # A third custard ties the count, and custard is the more recent: recency breaks the tie.
    await order_basket([(CUSTARD, 1)])
    usual = await compute_usual(veg)
    assert usual is not None and usual.lines[0].dish_id == CUSTARD
    assert usual.restaurant_id == "R007" and usual.times_ordered == 3


async def test_ignores_cancelled_orders(veg: Ctx, order_basket: OrderBasket):
    await order_basket([(DOSA, 1)])
    second = await order_basket([(DOSA, 1)])
    assert await compute_usual(veg) is not None
    await cancel_order(veg, order_id=second)
    assert await compute_usual(veg) is None


async def test_only_the_last_twenty_orders_count(veg: Ctx, order_basket: OrderBasket):
    await order_basket([(CUSTARD, 1)])
    await order_basket([(CUSTARD, 1)])
    # Twenty different baskets after them push both custard orders out of the window.
    r001 = ["D0001", "D0005", "D0006", "D0007", "D0008", "D0011", "D0012"]
    baskets = [[(dish, quantity)] for dish in r001 for quantity in (1, 2, 3)]
    assert MEMORY_WINDOW == 20
    for basket in baskets[:MEMORY_WINDOW]:
        await order_basket(basket)
    assert await compute_usual(veg) is None


async def test_narrows_by_restaurant_name(veg: Ctx, order_basket: OrderBasket):
    for _ in range(3):
        await order_basket([(DOSA, 1)])
    await order_basket([(CUSTARD, 1)])
    await order_basket([(CUSTARD, 1)])

    narrowed = await compute_usual(veg, restaurant="dosa JUNCTION")
    assert narrowed is not None and narrowed.restaurant_id == "R007"
    assert narrowed.times_ordered == 2
    assert (await compute_usual(veg, restaurant="chaat")) is not None
    assert await compute_usual(veg, restaurant="Pizza Palace") is None
    # Blank means no filter; LIKE wildcards are matched literally.
    assert (await compute_usual(veg, restaurant="  ")) is not None
    assert await compute_usual(veg, restaurant="%") is None


async def test_none_when_memory_is_off(veg: Ctx, order_basket: OrderBasket):
    await order_basket([(DOSA, 1)])
    await order_basket([(DOSA, 1)])
    await _memory(veg, False)
    assert await compute_usual(veg) is None
    assert await compute_usual(veg, restaurant="chaat") is None
    await _memory(veg, True)
    assert await compute_usual(veg) is not None


async def test_total_now_uses_todays_prices(veg: Ctx, order_basket: OrderBasket, db: AsyncSession):
    await order_basket([(DOSA, 2)])
    await order_basket([(DOSA, 2)])
    dish = await db.get(Dish, DOSA)
    assert dish is not None
    dish.price = 400
    await db.flush()
    usual = await compute_usual(veg)
    assert usual is not None and usual.total_now == 2 * 400 + DELIVERY_FEE_INR


async def test_another_users_orders_are_not_mine(
    veg: Ctx, order_basket: OrderBasket, make_user: Callable[..., Awaitable[Ctx]]
):
    await order_basket([(DOSA, 1)])
    await order_basket([(DOSA, 1)])
    other = await make_user(diet="veg", allergens=["peanut"])
    assert await compute_usual(other) is None
