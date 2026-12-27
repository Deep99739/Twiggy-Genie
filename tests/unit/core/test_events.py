"""The live snapshot behind /api/events, what counts as a change, and the stream loop."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock, sql_statements
from twiggy.api import events as events_api
from twiggy.api.events import stream_events
from twiggy.config import get_settings
from twiggy.core.cart import add_to_cart, update_cart_item
from twiggy.core.events import LiveSnapshot, live_changes, live_events, live_snapshot
from twiggy.core.live import Subscription, notify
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
    assert after.next_change == clock.now() + timedelta(seconds=3)  # when it is accepted

    clock.advance(3)  # one simulated minute
    assert (await live_snapshot(veg)).orders == [(order_id, "ACCEPTED")]
    clock.advance(3)
    assert (await live_snapshot(veg)).orders == [(order_id, "PREPARING")]
    await cancel_order(veg, order_id=order_id)
    assert (await live_snapshot(veg)).orders == [(order_id, "CANCELLED")]
    assert (await live_snapshot(veg)).next_change is None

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


async def test_old_orders_are_not_streamed(veg: Ctx, clock: Clock) -> None:
    await add_to_cart(veg, dish_id="D0001")
    await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    clock.advance(int(timedelta(hours=6, seconds=1).total_seconds()))
    _, events = await live_events(veg, None)
    assert [name for name, _ in events] == ["cart"]


# --- the stream loop ----------------------------------------------------------------------------


def _wall_clock() -> datetime:
    return datetime.now(UTC)


@pytest_asyncio.fixture
async def changes(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[Subscription]:
    """A committed veg user's subscription, on the wall clock."""
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, _wall_clock())).user_id
        await s.commit()
    subscription = Subscription(user_id)
    yield subscription
    subscription.close()


async def _commit[T](
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: str,
    work: Callable[[Ctx], Awaitable[T]],
) -> T:
    """`work` in a transaction of its own; nobody is notified."""
    async with sessionmaker() as s:
        result = await work(Ctx(session=s, user_id=user_id, now=_wall_clock))
        await s.commit()
    return result


async def _add_a_dish(ctx: Ctx) -> None:
    await add_to_cart(ctx, dish_id="D0001")


def _parse(frame: bytes) -> tuple[str, dict[str, Any]]:
    name, data = frame.decode().strip().split("\n", 1)
    return name.removeprefix("event: "), json.loads(data.removeprefix("data: "))


async def _frames(stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """The stream's events one by one, checking that it first says whose it is. Until all
    of what it sent is taken, the stream itself is held at sending it."""
    first = True
    async for sent in stream:
        for part in sent.split(b"\n\n")[:-1]:
            if first:
                assert part.startswith(b'event: user\ndata: {"user_id":"usr_')
            else:
                yield part
            first = False


async def _next(stream: AsyncIterator[bytes], *, within: float = 2.0) -> tuple[str, dict[str, Any]]:
    async with asyncio.timeout(within):
        return _parse(await anext(stream))


async def test_an_idle_stream_reads_once_and_holds_no_connection(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    pool = sessionmaker.kw["bind"].pool
    sent: list[bytes] = []
    with sql_statements(sessionmaker) as statements:
        async for frames in stream_events(sessionmaker, changes, _wall_clock, lifetime=1):
            sent.append(frames)
            assert pool.checkedout() == 0  # nothing is held while a frame is sent
            statements.clear()
    assert len(sent) == 1  # whose it is, and the cart, together
    events = [_parse(part) for part in sent[0].split(b"\n\n")[:-1]]
    assert events[0] == ("user", {"user_id": changes.user_id})
    assert [name for name, _ in events] == ["user", "cart"]
    assert statements == []  # nothing after the first read, for the rest of its life


async def test_a_signal_sends_the_change_at_once(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    stream = _frames(stream_events(sessionmaker, changes, _wall_clock, lifetime=30))
    assert (await _next(stream))[1]["item_count"] == 0

    waiting = asyncio.create_task(_next(stream, within=5))
    await asyncio.sleep(0.1)  # asleep by now
    await _commit(sessionmaker, changes.user_id, _add_a_dish)
    committed = time.monotonic()
    notify(changes.user_id)
    name, cart = await waiting
    assert name == "cart" and cart["item_count"] == 1
    assert time.monotonic() - committed < 1


async def test_a_change_made_in_another_copy_of_the_app_is_seen_on_the_next_look(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    """Nothing signals here: the other copy has its own list of open streams."""
    stream = _frames(stream_events(sessionmaker, changes, _wall_clock, lifetime=30, recheck=0.2))
    assert (await _next(stream))[1]["item_count"] == 0
    await _commit(sessionmaker, changes.user_id, _add_a_dish)
    name, cart = await _next(stream, within=3)
    assert name == "cart" and cart["item_count"] == 1


async def test_a_change_between_the_read_and_the_wait_is_not_lost(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    stream = _frames(stream_events(sessionmaker, changes, _wall_clock, lifetime=30))
    assert (await _next(stream))[1]["item_count"] == 0
    # The stream has read, and is held at sending the frame: it is not waiting yet.
    await _commit(sessionmaker, changes.user_id, _add_a_dish)
    notify(changes.user_id)
    assert (await _next(stream))[1]["item_count"] == 1


async def test_a_change_during_the_read_is_not_lost(
    sessionmaker: async_sessionmaker[AsyncSession],
    changes: Subscription,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = 0

    async def read_then_change(ctx: Ctx, before: LiveSnapshot | None) -> Any:
        nonlocal reads
        reads += 1
        answer = await live_events(ctx, before)
        if reads == 1:  # committed after this read saw the old rows, before it returned
            await _commit(sessionmaker, changes.user_id, _add_a_dish)
            notify(changes.user_id)
        return answer

    monkeypatch.setattr(events_api, "live_events", read_then_change)
    stream = _frames(stream_events(sessionmaker, changes, _wall_clock, lifetime=30))
    assert (await _next(stream))[1]["item_count"] == 0
    assert (await _next(stream))[1]["item_count"] == 1
    assert reads == 2


async def test_order_statuses_arrive_when_due_with_one_read_each(
    sessionmaker: async_sessionmaker[AsyncSession],
    changes: Subscription,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ORDER_SIM_SECONDS_PER_MINUTE", "0.3")
    get_settings.cache_clear()

    async def order(ctx: Ctx) -> dict[str, str]:
        await add_to_cart(ctx, dish_id="D0001")
        preview = await preview_order(ctx)
        placed = await place_order(ctx, confirmation_id=preview.confirmation_id)
        return {entry.status: entry.at for entry in placed.order.timeline}

    due = await _commit(sessionmaker, changes.user_id, order)
    reads = 0

    async def counted(ctx: Ctx, before: LiveSnapshot | None) -> Any:
        nonlocal reads
        reads += 1
        return await live_events(ctx, before)

    monkeypatch.setattr(events_api, "live_events", counted)
    stream = _frames(stream_events(sessionmaker, changes, _wall_clock, lifetime=60))
    assert (await _next(stream))[0] == "cart"
    seen: list[str] = []
    while "DELIVERED" not in seen:
        name, data = await _next(stream, within=30)
        assert name == "order"
        late = (_wall_clock() - datetime.fromisoformat(due[data["status"]])).total_seconds()
        assert 0 <= late < 1, (data["status"], late)
        seen.append(data["status"])
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert reads == 5  # one for each: no polling in between

    # Delivered: nothing left to wait for.
    with pytest.raises(TimeoutError):
        await _next(stream, within=1)
    assert reads == 5


async def test_a_stream_checks_who_is_calling_before_every_read(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    welcome = True

    async def allowed() -> bool:
        return welcome

    stream = _frames(
        stream_events(sessionmaker, changes, _wall_clock, lifetime=30, allowed=allowed)
    )
    assert (await _next(stream))[0] == "cart"
    # Signed out, and the cart changed: the stream ends without sending the change.
    await _commit(sessionmaker, changes.user_id, _add_a_dish)
    welcome = False
    notify(changes.user_id)
    started = time.monotonic()
    assert [frame async for frame in stream] == []
    assert time.monotonic() - started < 2  # ended by the check, not the lifetime


async def test_a_caller_refused_from_the_start_is_sent_nothing(
    sessionmaker: async_sessionmaker[AsyncSession], changes: Subscription
) -> None:
    """Signed out between the route's own check and the stream's first read."""

    async def allowed() -> bool:
        return False

    stream = stream_events(sessionmaker, changes, _wall_clock, lifetime=30, allowed=allowed)
    assert [frame async for frame in stream] == []
