"""Helpers shared by tests: a controllable clock and catalogue lookups.

Kept out of conftest.py so test modules can import them as a normal module.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.util import identity_key

from twiggy.core.policy import check_dish
from twiggy.core.tokens import verify_bearer
from twiggy.core.types import Ctx
from twiggy.db.models import Dish, Order, Profile, Restaurant


class Clock:
    """Controllable clock for tests: starts at a fixed instant, moves only when told."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


@contextmanager
def sql_statements(sessionmaker: async_sessionmaker[AsyncSession]) -> Iterator[list[str]]:
    """Every SQL statement run on `sessionmaker`'s engine during the block, and every
    connection taken from its pool (a pooled connection is pinged before it is used)."""
    engine = sessionmaker.kw["bind"].sync_engine
    seen: list[str] = []

    def on_statement(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        seen.append(statement)

    def on_checkout(*_: Any) -> None:
        seen.append("(connection checkout)")

    event.listen(engine, "before_cursor_execute", on_statement)
    event.listen(engine, "checkout", on_checkout)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", on_statement)
        event.remove(engine, "checkout", on_checkout)


async def bearer_user(
    db: AsyncSession, token: str, now: datetime, *, resource: str | None = None
) -> str | None:
    """The user id `verify_bearer` answers with, or None if it refuses the token."""
    bearer = await verify_bearer(db, token, now, resource=resource)
    return None if bearer is None else bearer.user_id


async def count_orders(db: AsyncSession) -> int:
    """Every order row `db` can see, committed or pending in its own transaction."""
    return await db.scalar(select(func.count()).select_from(Order)) or 0


async def find_dish(
    db: AsyncSession,
    *,
    city: str | None = None,
    restaurant_id: str | None = None,
    allergen: str | None = None,
    veg_type: str | None = None,
    open: bool | None = None,
    compatible_with: Ctx | None = None,
) -> Dish:
    """Return the first dish (by id) that matches every filter given."""
    query = select(Dish).join(Restaurant).order_by(Dish.id)
    if city is not None:
        query = query.where(Restaurant.city == city)
    if restaurant_id is not None:
        query = query.where(Dish.restaurant_id == restaurant_id)
    if allergen is not None:
        query = query.where(Dish.allergens.any_() == allergen)
    if veg_type is not None:
        query = query.where(Dish.veg_type == veg_type)
    if open is not None:
        query = query.where(Restaurant.is_open.is_(open))
    dishes = (await db.scalars(query)).all()

    if compatible_with is not None:
        profile = await db.get(Profile, compatible_with.user_id)
        assert profile is not None, f"find_dish: no profile for user {compatible_with.user_id}"
        dishes = [
            dish
            for dish in dishes
            if check_dish(
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                allergens=dish.allergens,
                diet=profile.diet,
                profile_allergens=profile.allergens,
            )[0]
        ]

    if not dishes:
        filters = {
            "city": city,
            "restaurant_id": restaurant_id,
            "allergen": allergen,
            "veg_type": veg_type,
            "open": open,
            "compatible_with": compatible_with and compatible_with.user_id,
        }
        given = {k: v for k, v in filters.items() if v is not None}
        raise AssertionError(f"find_dish: no dish matches {given}")
    return dishes[0]


async def _write_restaurant(
    db: AsyncSession, restaurant_id: str, values: dict[str, Any], *, refresh: bool = True
) -> None:
    """Commit new column values from a separate session, then refresh `db`'s copy.

    Using a separate session means only these values are committed; whatever the
    test has pending in `db` stays uncommitted and is rolled back with it.
    """
    async with AsyncSession(db.bind) as writer:
        await writer.execute(
            update(Restaurant).where(Restaurant.id == restaurant_id).values(values)
        )
        await writer.commit()
    loaded = db.identity_map.get(identity_key(Restaurant, restaurant_id))
    if refresh and loaded is not None:
        await db.refresh(loaded)


@asynccontextmanager
async def catalog_patch(db: AsyncSession, restaurant_id: str, **fields: Any) -> AsyncIterator[None]:
    """Change a restaurant's columns for the duration of the block, committed.

    Restaurants survive per-test truncation, so the original values are written
    back and committed afterwards, even if the block raises.
    """
    columns = [getattr(Restaurant, name) for name in fields]
    original = (await db.execute(select(*columns).where(Restaurant.id == restaurant_id))).one()
    await _write_restaurant(db, restaurant_id, fields)
    restore = dict(zip(fields, original, strict=True))
    try:
        yield
    except BaseException:
        # `db` may be in a failed transaction; refreshing it would mask the real error.
        await _write_restaurant(db, restaurant_id, restore, refresh=False)
        raise
    await _write_restaurant(db, restaurant_id, restore)
