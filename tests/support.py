"""Helpers shared by tests: a controllable clock and catalogue lookups.

Kept out of conftest.py so test modules can import them as a normal module.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.policy import check_dish
from twiggy.core.types import Ctx
from twiggy.db.models import Dish, Profile, Restaurant


class Clock:
    """Controllable clock for tests: starts at a fixed instant, moves only when told."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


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


@asynccontextmanager
async def catalog_patch(db: AsyncSession, restaurant_id: str, **fields: Any) -> AsyncIterator[None]:
    """Change a restaurant's columns for the duration of the block, committed.

    Restaurants survive per-test truncation, so the original values are written
    back and committed afterwards, even if the block raises.
    """
    columns = [getattr(Restaurant, name) for name in fields]
    original = (await db.execute(select(*columns).where(Restaurant.id == restaurant_id))).one()
    by_id = update(Restaurant).where(Restaurant.id == restaurant_id)
    await db.execute(by_id.values(**fields))
    await db.commit()
    try:
        yield
    except BaseException:
        # The session may be unusable after the error; start clean before restoring.
        await db.rollback()
        raise
    finally:
        await db.execute(by_id.values(dict(zip(fields, original, strict=True))))
        await db.commit()
