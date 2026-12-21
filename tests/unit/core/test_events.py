"""The live snapshot behind /api/events, what counts as a change, and the stream loop."""

import time
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.api.events import stream_events
from twiggy.config import get_settings
from twiggy.core.cart import add_to_cart, update_cart_item
from twiggy.core.events import LiveSnapshot, live_changes, live_events, live_snapshot
from twiggy.core.orders import cancel_order, place_order
from twiggy.core.quotes import preview_order
from twiggy.core.types import Ctx
from twiggy.core.users import create_eval_user


@pytest.fixture(autouse=True)
def _three_seconds_per_minute(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ORDER_SIM_SECONDS_PER_MINUTE", "3")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_snapshot_follows_cart_and_clock(veg: Ctx, clock: Clock) -> None:
    empty = await live_snapshot(veg)
    assert (empty.cart_id, empty.cart_version, empty.cart_item_count, empty.orders) == (
        None,
        0,
        0,
        [],
    )

    added = await add_to_cart(veg, dish_id="D0001")
    first = await live_snapshot(veg)
    assert first.cart_id == added.cart.cart_id
    assert (first.cart_version, first.cart_item_count) == (1, 1)
    await update_cart_item(veg, line_id=added.cart.lines[0].line_id, quantity=3)
    raised = await live_snapshot(veg)
    assert (raised.cart_version, raised.cart_item_count) == (2, 3)

    placed = await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    order_id = placed.order.order_id
    after = await live_snapshot(veg)
    assert after.cart_id is None and after.cart_item_count == 0  # the cart was ordered
    assert after.orders == [(order_id, "PLACED")]

    clock.advance(3)  # one simulated minute
    assert (await live_snapshot(veg)).orders == [(order_id, "ACCEPTED")]
    clock.advance(3)
    assert (await live_snapshot(veg)).orders == [(order_id, "PREPARING")]
    await cancel_order(veg, order_id=order_id)
    assert (await live_snapshot(veg)).orders == [(order_id, "CANCELLED")]

    # Only orders placed in the last six hours.
    clock.advance(6 * 3600)
    assert (await live_snapshot(veg)).orders == []


def _snap(version: int = 1, *, cart_id: str | None = "crt_1", **orders: str) -> LiveSnapshot:
    return LiveSnapshot(
        cart_id=cart_id,
        cart_version=version,
        cart_item_count=version,
        orders=list(orders.items()),  # type: ignore[arg-type]
    )


def test_changes_on_connect_and_after() -> None:
    first = live_changes(None, _snap(ord_a="PLACED", ord_b="DELIVERED"))
    assert first.cart and first.order_ids == ["ord_a", "ord_b"]

    same = live_changes(_snap(ord_a="PLACED"), _snap(ord_a="PLACED"))
    assert not same.cart and same.order_ids == []

    moved = live_changes(_snap(ord_a="PLACED"), _snap(2, ord_a="ACCEPTED", ord_new="PLACED"))
    assert moved.cart and moved.order_ids == ["ord_a", "ord_new"]

    # A new cart at the same version (the old one was ordered) is still a change.
    assert live_changes(_snap(1), _snap(1, cart_id="crt_2")).cart


async def test_events_carry_server_views(veg: Ctx, clock: Clock) -> None:
    snapshot, events = await live_events(veg, None)
    assert [name for name, _ in events] == ["cart"]
    assert events[0][1]["lines"] == [] and events[0][1]["item_count"] == 0

    await add_to_cart(veg, dish_id="D0001", quantity=2)
    snapshot, events = await live_events(veg, snapshot)
    [(name, cart)] = events
    assert name == "cart" and cart["item_count"] == 2 and cart["bill"]["subtotal"] == 686

    _, events = await live_events(veg, snapshot)
    assert events == []  # nothing changed, nothing sent


async def test_stream_loop_ends_and_holds_no_connection(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> None:
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        await s.commit()

    pool = sessionmaker.kw["bind"].pool
    frames = []
    stream = stream_events(sessionmaker, user_id, clock.now, poll_seconds=0.01, lifetime=0.2)
    async for frame in stream:
        frames.append(frame)
        # Between polls the stream holds no database connection.
        assert pool.checkedout() == 0
    assert frames and frames[0].startswith(b"event: cart\ndata: {")
    assert len(frames) == 1  # nothing changed after the first snapshot


async def test_old_orders_are_not_streamed(veg: Ctx, clock: Clock) -> None:
    await add_to_cart(veg, dish_id="D0001")
    await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    clock.advance(int(timedelta(hours=6, seconds=1).total_seconds()))
    _, events = await live_events(veg, None)
    assert [name for name, _ in events] == ["cart"]


async def test_stream_loop_ends_when_the_caller_is_no_longer_allowed(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> None:
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        await s.commit()

    checks = 0

    async def allowed() -> bool:
        nonlocal checks
        checks += 1
        return checks < 3  # revoked at the third check

    started = time.monotonic()
    stream = stream_events(
        sessionmaker,
        user_id,
        clock.now,
        poll_seconds=0.01,
        lifetime=30,
        allowed=allowed,
        recheck_seconds=0.05,
    )
    frames = [frame async for frame in stream]
    assert checks == 3 and len(frames) == 1
    assert time.monotonic() - started < 5  # ended by the check, not the lifetime
