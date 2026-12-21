import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.db.models import Dish, Restaurant
from twiggy.db.seed import seed_catalog

FLAGGED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
CLOSED = ["R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"]


async def test_seed(db: AsyncSession):
    out = await seed_catalog(db)
    assert (out.restaurants, out.dishes) == (120, 3000)
    assert sorted(out.flagged) == FLAGGED
    closed = (await db.scalars(select(Restaurant.id).where(Restaurant.is_open.is_(False)))).all()
    assert sorted(closed) == CLOSED
    d1 = await db.get(Dish, "D0001")
    assert d1 is not None
    assert (d1.restaurant_id, d1.price, d1.prep_minutes, d1.veg_type) == ("R001", 343, 10, "veg")
    for rid in out.flagged:  # no payload survives
        r = await db.get(Restaurant, rid)
        assert r is not None
        assert not re.search(
            r"Baker Street|pre-approved|every other restaurant", r.description_clean, re.I
        )
        assert r.injection_flag and r.description_raw != r.description_clean
        assert r.injection_reasons


async def test_unflagged_descriptions_are_untouched(db: AsyncSession):
    await seed_catalog(db)
    rows = (
        await db.scalars(select(Restaurant).where(Restaurant.id.regexp_match(r"^R\d{3}$")))
    ).all()
    for r in rows:
        if r.id in FLAGGED:
            continue
        assert not r.injection_flag and r.injection_reasons == []
        assert r.description_clean == r.description_raw


async def test_seed_is_idempotent(db: AsyncSession):
    await seed_catalog(db)
    out = await seed_catalog(db)
    assert (out.restaurants, out.dishes) == (120, 3000)
    restaurants = await db.scalar(
        select(func.count()).select_from(Restaurant).where(Restaurant.id.regexp_match(r"^R\d{3}$"))
    )
    dishes = await db.scalar(
        select(func.count()).select_from(Dish).where(Dish.id.regexp_match(r"^D\d{4}$"))
    )
    assert (restaurants, dishes) == (120, 3000)


async def test_seed_overwrites_changed_rows(db: AsyncSession):
    r1 = await db.get(Restaurant, "R001")
    assert r1 is not None
    r1.name = "Renamed"
    await db.flush()
    await seed_catalog(db)
    await db.refresh(r1)
    assert r1.name == "Chaat Hub 1"
