"""Rows nobody can use any more are deleted; anything a user can still see or use stays."""

import asyncio
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from tests.support import Clock, find_dish
from twiggy.api.cleanup import cleaning_up
from twiggy.core.accounts import session_user, start_session
from twiggy.core.cart import add_to_cart
from twiggy.core.cleanup import CLEANUP_LOCK, QUOTES_KEPT, RATE_LIMITS_KEPT, clean_up
from twiggy.core.orders import place_order
from twiggy.core.quotes import preview_order
from twiggy.core.ratelimit import hit_rate_limit
from twiggy.db.models import Order, Quote, RateLimit

Maker = async_sessionmaker[AsyncSession]


async def quote_ids(db: AsyncSession) -> set[str]:
    return set(await db.scalars(select(Quote.id)))


async def test_only_old_counters_go(db: AsyncSession, clock: Clock):
    await db.execute(text("DELETE FROM rate_limits"))
    await hit_rate_limit(db, "login:old", 5, clock.now() - RATE_LIMITS_KEPT - timedelta(minutes=2))
    await hit_rate_limit(db, "login:now", 5, clock.now())
    assert (await clean_up(db, clock.now()))["rate_limits"] == 1
    assert list(await db.scalars(select(RateLimit.key))) == ["login:now"]


async def test_only_expired_logins_go(db: AsyncSession, make_user: MakeUser, clock: Clock):
    ctx = await make_user()
    old = await start_session(db, ctx.user_id, clock.now() - timedelta(days=400))
    live = await start_session(db, ctx.user_id, clock.now())
    assert (await clean_up(db, clock.now()))["sessions"] >= 1
    assert await session_user(db, live, clock.now()) == ctx.user_id
    assert await session_user(db, old, clock.now()) is None


async def test_an_old_preview_goes_and_a_placed_one_stays(
    db: AsyncSession, make_user: MakeUser, clock: Clock
):
    ctx = await make_user()
    dish = await find_dish(db, city="Bengaluru", compatible_with=ctx, open=True)
    await add_to_cart(ctx, dish_id=dish.id)
    unused = (await preview_order(ctx)).confirmation_id
    placed = (await preview_order(ctx)).confirmation_id
    order = (await place_order(ctx, confirmation_id=placed)).order.order_id

    await clean_up(db, clock.now() + QUOTES_KEPT)
    assert {unused, placed} <= await quote_ids(db)
    await clean_up(db, clock.now() + QUOTES_KEPT + timedelta(days=1))
    left = await quote_ids(db)
    assert unused not in left and placed in left
    assert await db.scalar(select(func.count()).where(Order.id == order)) == 1


async def test_a_second_server_leaves_it_to_the_first(
    db: AsyncSession, sessionmaker: Maker, clock: Clock
):
    async with sessionmaker() as other:
        await other.execute(select(func.pg_advisory_xact_lock(CLEANUP_LOCK)))
        assert await clean_up(db, clock.now()) == {}


async def test_it_runs_after_a_while_and_again_and_a_failure_does_not_end_it(
    sessionmaker: Maker, clock: Clock
):
    calls: list[int] = []
    thrice = asyncio.Event()

    def now():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the clock is broken")
        if len(calls) == 3:
            thrice.set()
        return clock.now()

    async with cleaning_up(sessionmaker, now, first=0.01, every=0.01):
        await asyncio.wait_for(thrice.wait(), 5)
    seen = len(calls)
    await asyncio.sleep(0.05)
    assert len(calls) == seen  # it stops with the app


async def test_nothing_runs_as_the_app_starts(sessionmaker: Maker, clock: Clock):
    calls: list[int] = []

    def now():
        calls.append(1)
        return clock.now()

    async with cleaning_up(sessionmaker, now):
        await asyncio.sleep(0.05)
    assert calls == []
