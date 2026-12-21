import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock, catalog_patch, find_dish
from twiggy.core.types import Ctx
from twiggy.db.models import Dish, Profile, Restaurant, User


async def test_find_dish_applies_every_filter(db: AsyncSession):
    dish = await find_dish(db, city="Bengaluru", allergen="peanut", veg_type="veg", open=True)
    restaurant = await db.get(Restaurant, dish.restaurant_id)
    assert restaurant is not None
    assert restaurant.city == "Bengaluru" and restaurant.is_open
    assert "peanut" in dish.allergens and dish.veg_type == "veg"


async def test_find_dish_returns_lowest_id(db: AsyncSession):
    assert (await find_dish(db, restaurant_id="R001")).id == "D0001"


async def test_find_dish_closed_restaurant(db: AsyncSession):
    dish = await find_dish(db, open=False)
    restaurant = await db.get(Restaurant, dish.restaurant_id)
    assert restaurant is not None and not restaurant.is_open


async def test_find_dish_compatible_with_profile(db: AsyncSession, clock: Clock):
    db.add(User(id="u_veg", email="veg@x.in"))
    await db.flush()
    db.add(Profile(user_id="u_veg", diet="veg", allergens=["dairy"]))
    await db.flush()
    veg = Ctx(session=db, user_id="u_veg", now=clock.now)
    dish = await find_dish(db, restaurant_id="R002", compatible_with=veg)
    assert dish.restaurant_id == "R002"
    assert dish.veg_type == "veg" and "dairy" not in dish.allergens


async def test_find_dish_fails_clearly_when_nothing_matches(db: AsyncSession):
    with pytest.raises(AssertionError, match="no dish matches"):
        await find_dish(db, restaurant_id="R_NOPE")


async def _is_open(sessionmaker: async_sessionmaker[AsyncSession], rid: str) -> bool | None:
    async with sessionmaker() as other:
        return await other.scalar(select(Restaurant.is_open).where(Restaurant.id == rid))


async def test_catalog_patch_commits_and_restores(
    db: AsyncSession, sessionmaker: async_sessionmaker[AsyncSession]
):
    async with catalog_patch(db, "R001", is_open=False, name="Shut"):
        assert await _is_open(sessionmaker, "R001") is False
    assert await _is_open(sessionmaker, "R001") is True
    async with sessionmaker() as other:
        assert await other.scalar(select(Restaurant.name).where(Restaurant.id == "R001")) == (
            "Chaat Hub 1"
        )


async def test_catalog_patch_restores_after_an_error(
    db: AsyncSession, sessionmaker: async_sessionmaker[AsyncSession]
):
    with pytest.raises(RuntimeError):
        async with catalog_patch(db, "R001", is_open=False):
            raise RuntimeError("boom")
    assert await _is_open(sessionmaker, "R001") is True


async def test_catalog_patch_does_not_commit_the_callers_work(
    db: AsyncSession, sessionmaker: async_sessionmaker[AsyncSession]
):
    async with catalog_patch(db, "R001", is_open=False):
        r2 = await db.get(Restaurant, "R002")
        assert r2 is not None
        r2.name = "Leaked"
        await db.flush()
    async with sessionmaker() as other:
        assert await other.scalar(select(Restaurant.name).where(Restaurant.id == "R002")) != (
            "Leaked"
        )


async def test_catalog_patch_refreshes_a_loaded_restaurant(db: AsyncSession):
    r1 = await db.get(Restaurant, "R001")
    assert r1 is not None and r1.is_open
    async with catalog_patch(db, "R001", is_open=False):
        assert r1.is_open is False
    assert r1.is_open is True


async def test_catalog_patch_lets_a_database_error_propagate_and_still_restores(
    db: AsyncSession, sessionmaker: async_sessionmaker[AsyncSession]
):
    r1 = await db.get(Restaurant, "R001")  # loaded, so the helper would try to refresh it
    assert r1 is not None
    with pytest.raises(IntegrityError):
        async with catalog_patch(db, "R001", is_open=False):
            db.add(
                Dish(
                    id="D_BAD",
                    restaurant_id="R_MISSING",
                    name="Orphan",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=[],
                    price=100,
                    prep_minutes=5,
                    rating=4.0,
                )
            )
            await db.flush()
    assert await _is_open(sessionmaker, "R001") is True
