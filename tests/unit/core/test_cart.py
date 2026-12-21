import asyncio
import re

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from tests.support import Clock, catalog_patch, find_dish
from twiggy.core.cart import (
    CartResult,
    add_to_cart,
    clear_cart,
    load_active_cart,
    update_cart_item,
    view_cart,
)
from twiggy.core.constants import MAX_CART_LINES, MAX_CART_TOTAL_INR, MAX_QTY_PER_LINE
from twiggy.core.errors import DomainError
from twiggy.core.policy import check_dish
from twiggy.core.types import Ctx
from twiggy.core.users import create_eval_user, update_profile
from twiggy.db.models import Cart, CartLine, Dish, Restaurant

# R001 (Bengaluru, open): veg dishes without peanut, all priced 343.
VEG_343 = ["D0001", "D0006", "D0011", "D0012", "D0018", "D0019", "D0025"]
TEST_RESTAURANT = "R_CART_TEST"


def _codes(result: CartResult) -> list[str]:
    return [m.code for m in result.messages]


async def _test_restaurant(db: AsyncSession, dishes: list[dict[str, object]]) -> list[str]:
    """Add a Bengaluru restaurant with these dishes to `db` (never committed)."""
    db.add(
        Restaurant(
            id=TEST_RESTAURANT,
            name="Cart Test Kitchen",
            city="Bengaluru",
            cuisine="Test",
            description_raw="Test.",
            description_clean="Test.",
            lat=12.97,
            lng=77.59,
            rating=4.0,
            price_band=1,
            is_open=True,
            open_hours="00:00-23:59",
        )
    )
    await db.flush()
    ids = []
    for i, values in enumerate(dishes):
        dish_id = f"DT{i:03d}"
        fields: dict[str, object] = {
            "name": f"Test Dish {i}",
            "veg_type": "veg",
            "jain_friendly": True,
            "spice_level": 1,
            "allergens": [],
            "price": 10,
            "prep_minutes": 10,
            "rating": 4.0,
            **values,
        }
        db.add(Dish(id=dish_id, restaurant_id=TEST_RESTAURANT, **fields))
        ids.append(dish_id)
    await db.flush()
    return ids


# --- adding -------------------------------------------------------------------------------


async def test_add_and_total(veg: Ctx):
    result = await add_to_cart(veg, dish_id="D0001", quantity=2)
    cart = result.cart
    assert len(cart.lines) == 1 and cart.version == 1 and cart.eta_minutes == 32
    assert cart.bill.model_dump() == {
        "subtotal": 686,
        "delivery_fee": 0,
        "total": 686,
        "currency": "INR",
    }
    assert cart.restaurant is not None and cart.restaurant.id == "R001"
    assert cart.restaurant.is_open
    assert cart.item_count == 2
    assert cart.cart_id is not None and re.fullmatch(r"crt_[0-9a-f]{24}", cart.cart_id)
    line = cart.lines[0]
    assert re.fullmatch(r"ln_[0-9a-f]{24}", line.line_id)
    assert (line.dish_id, line.name, line.quantity, line.unit_price, line.line_total) == (
        "D0001",
        "Mysore Masala Dosa",
        2,
        343,
        686,
    )
    assert (line.veg_type, line.spice_level, line.allergens) == ("veg", 4, [])
    assert result.messages == []


async def test_adding_again_increases_quantity(veg: Ctx):
    first = (await add_to_cart(veg, dish_id="D0001")).cart
    cart = (await add_to_cart(veg, dish_id="D0001", quantity=2)).cart
    assert len(cart.lines) == 1 and cart.lines[0].quantity == 3 and cart.version == 2
    assert cart.lines[0].line_id == first.lines[0].line_id
    assert cart.cart_id == first.cart_id


async def test_lines_keep_insertion_order_and_eta_uses_slowest_dish(veg: Ctx):
    for dish_id in ["D0025", "D0005", "D0013"]:
        await add_to_cart(veg, dish_id=dish_id)
    cart = (await view_cart(veg)).cart
    assert [line.dish_id for line in cart.lines] == ["D0025", "D0005", "D0013"]
    assert cart.eta_minutes == 30 + 22  # D0005 prep 30, travel 22 from the default address
    assert cart.item_count == 3 and cart.bill.total == 343 + 286 + 286


async def test_allergen_is_blocked(veg: Ctx, db: AsyncSession):
    dish = await find_dish(db, city="Bengaluru", allergen="peanut", veg_type="veg", open=True)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=dish.id)
    assert e.value.code == "allergen_conflict"
    assert "peanut" in e.value.message
    assert e.value.details is not None
    alts = e.value.details["safe_alternatives"]
    assert 0 < len(alts) <= 3 and all(a["compatible"] for a in alts)
    assert all(a["restaurant_id"] == dish.restaurant_id for a in alts)
    assert [r["code"] for r in e.value.details["blocked_reasons"]] == ["allergen_conflict"]
    assert (await view_cart(veg)).cart.lines == []


@pytest.mark.parametrize(
    "diet,veg_type,jain",
    [
        ("veg", "nonveg", False),
        ("veg", "egg", False),
        ("jain", "veg", False),
        ("eggetarian", "nonveg", False),
    ],
)
async def test_diet_is_blocked(
    make_user: MakeUser, db: AsyncSession, diet: str, veg_type: str, jain: bool
):
    ctx = await make_user(diet=diet)
    dish = await db.scalar(
        select(Dish)
        .join(Restaurant)
        .where(
            Restaurant.city == "Bengaluru",
            Restaurant.is_open.is_(True),
            Dish.veg_type == veg_type,
            Dish.jain_friendly.is_(jain),
        )
        .order_by(Dish.id)
        .limit(1)
    )
    assert dish is not None
    with pytest.raises(DomainError) as e:
        await add_to_cart(ctx, dish_id=dish.id)
    assert e.value.code == "diet_conflict"
    assert e.value.details is not None
    alts = e.value.details["safe_alternatives"]
    assert all(a["compatible"] and a["restaurant_id"] == dish.restaurant_id for a in alts)
    assert (await view_cart(ctx)).cart.lines == []


async def test_safe_alternatives_are_closest_in_price(veg: Ctx, db: AsyncSession):
    requested = await db.get(Dish, "D0010")  # Lemon Rice, peanut, 228
    assert requested is not None
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0010")
    assert e.value.details is not None
    alts = e.value.details["safe_alternatives"]

    menu = (await db.scalars(select(Dish).where(Dish.restaurant_id == "R001"))).all()
    compatible = [
        d
        for d in menu
        if check_dish(
            veg_type=d.veg_type,
            jain_friendly=d.jain_friendly,
            allergens=d.allergens,
            diet="veg",
            profile_allergens=["peanut"],
        )[0]
    ]
    expected = sorted(compatible, key=lambda d: (abs(d.price - 228), -d.rating, d.id))[:3]
    assert [a["id"] for a in alts] == [d.id for d in expected]
    assert len(alts) == 3
    assert all(a["eta_minutes"] == a["prep_minutes"] + 22 for a in alts)


async def test_safe_alternatives_empty_when_nothing_fits(veg: Ctx, db: AsyncSession):
    [dish_id] = await _test_restaurant(db, [{"veg_type": "nonveg", "jain_friendly": False}])
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=dish_id)
    assert e.value.code == "diet_conflict"
    assert e.value.details is not None and e.value.details["safe_alternatives"] == []


async def test_closed_restaurant(veg: Ctx, db: AsyncSession):
    dish = await find_dish(db, restaurant_id="R013", compatible_with=veg)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=dish.id)
    assert e.value.code == "restaurant_closed"
    assert (await view_cart(veg)).cart.lines == []


async def test_one_restaurant_per_cart(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    other = await find_dish(db, restaurant_id="R002", compatible_with=veg)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=other.id)
    assert e.value.code == "cart_restaurant_conflict"
    assert e.value.details is not None
    assert e.value.details["current_restaurant"]["id"] == "R001"
    assert (await view_cart(veg)).cart.version == 1

    result = await add_to_cart(veg, dish_id=other.id, replace_cart=True)
    cart = result.cart
    assert cart.restaurant is not None and cart.restaurant.id == "R002"
    assert len(cart.lines) == 1 and cart.lines[0].dish_id == other.id
    assert cart.version == 2  # emptying and adding is one change
    assert "far_restaurant" in _codes(result)  # R002 is in Mumbai


async def test_replace_cart_keeps_lines_from_the_same_restaurant(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    cart = (await add_to_cart(veg, dish_id="D0006", replace_cart=True)).cart
    assert [line.dish_id for line in cart.lines] == ["D0001", "D0006"]


async def test_cross_city_add_warns_far_restaurant(veg: Ctx, db: AsyncSession):
    other = await find_dish(db, restaurant_id="R002", compatible_with=veg)
    result = await add_to_cart(veg, dish_id=other.id)
    far = [m for m in result.messages if m.code == "far_restaurant"]
    assert len(far) == 1 and far[0].severity == "requires_buyer_review"
    assert result.cart.eta_minutes is not None and result.cart.eta_minutes > 1000
    assert "far_restaurant" in _codes(await view_cart(veg))


async def test_untracked_allergens_are_flagged(make_user: MakeUser):
    ctx = await make_user(diet="veg", allergens=["kiwi"])
    empty = await view_cart(ctx)
    assert empty.cart.lines == []
    added = await add_to_cart(ctx, dish_id="D0001")
    for result in (empty, added):
        untracked = [m for m in result.messages if m.code == "allergen_untracked"]
        assert len(untracked) == 1 and untracked[0].severity == "requires_buyer_review"
        assert "kiwi" in untracked[0].content


# --- limits -------------------------------------------------------------------------------


@pytest.mark.parametrize("q", [0, -1, 21])
async def test_quantity_limits(veg: Ctx, q: int):
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0001", quantity=q)
    assert e.value.code == "quantity_out_of_range"
    assert (await view_cart(veg)).cart.lines == []


async def test_twenty_is_fine_but_one_more_is_not(veg: Ctx):
    cart = (await add_to_cart(veg, dish_id="D0001", quantity=MAX_QTY_PER_LINE)).cart
    assert cart.lines[0].quantity == 20
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0001")
    assert e.value.code == "quantity_out_of_range"
    after = (await view_cart(veg)).cart
    assert after.version == 1 and after.lines[0].quantity == 20


async def test_repeated_adds_reach_the_line_cap(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001", quantity=10)
    await add_to_cart(veg, dish_id="D0001", quantity=10)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0001")
    assert e.value.code == "quantity_out_of_range"
    after = (await view_cart(veg)).cart
    assert after.version == 2 and after.lines[0].quantity == 20


async def test_cart_total_cap(veg: Ctx):
    for dish_id in VEG_343[:3]:
        await add_to_cart(veg, dish_id=dish_id, quantity=20)  # 3 x 6860 = 20580
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=VEG_343[3], quantity=20)  # would be 27440
    assert e.value.code == "cart_limit_exceeded"
    assert e.value.details is not None and e.value.details["limit"] == MAX_CART_TOTAL_INR
    cart = (await view_cart(veg)).cart
    assert cart.version == 3 and cart.bill.total == 20580 and len(cart.lines) == 3

    # A small add fits, but raising it past the cap through an update does not.
    await add_to_cart(veg, dish_id=VEG_343[3])
    with pytest.raises(DomainError) as e:
        await update_cart_item(veg, dish_id=VEG_343[3], quantity=20)
    assert e.value.code == "cart_limit_exceeded"
    cart = (await view_cart(veg)).cart
    assert cart.version == 4 and cart.bill.total == 20580 + 343


async def test_cart_line_count_cap(veg: Ctx, db: AsyncSession):
    ids = await _test_restaurant(db, [{} for _ in range(MAX_CART_LINES + 1)])
    for dish_id in ids[:MAX_CART_LINES]:
        await add_to_cart(veg, dish_id=dish_id)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id=ids[MAX_CART_LINES])
    assert e.value.code == "cart_limit_exceeded"
    assert e.value.details is not None and e.value.details["limit"] == MAX_CART_LINES
    cart = (await view_cart(veg)).cart
    assert len(cart.lines) == MAX_CART_LINES and cart.version == MAX_CART_LINES
    # Raising the quantity of a line already in the cart still works.
    cart = (await add_to_cart(veg, dish_id=ids[0])).cart
    assert cart.lines[0].quantity == 2


async def test_rejected_calls_leave_the_cart_unchanged(veg: Ctx, db: AsyncSession):
    before = (await add_to_cart(veg, dish_id="D0001", quantity=2)).cart
    peanut = await find_dish(db, city="Bengaluru", allergen="peanut", veg_type="veg", open=True)
    closed = await find_dish(db, restaurant_id="R013", compatible_with=veg)
    other = await find_dish(db, restaurant_id="R002", compatible_with=veg)
    attempts = [
        {"dish_id": peanut.id},
        {"dish_id": closed.id},
        {"dish_id": other.id},
        {"dish_id": "D0001", "quantity": 19},
        {"dish_id": "D0001", "quantity": 0},
        {"dish_id": "D9999"},
    ]
    for kwargs in attempts:
        with pytest.raises(DomainError):
            await add_to_cart(veg, **kwargs)  # type: ignore[arg-type]
    for kwargs in [{"dish_id": "D0006", "quantity": 1}, {"line_id": "ln_x", "quantity": 1}]:
        with pytest.raises(DomainError):
            await update_cart_item(veg, **kwargs)  # type: ignore[arg-type]
    assert (await view_cart(veg)).cart == before


# --- updating, clearing, viewing ----------------------------------------------------------


async def test_update_by_line_or_dish_and_remove_at_zero(veg: Ctx, db: AsyncSession):
    added = (await add_to_cart(veg, dish_id="D0001")).cart
    line_id = added.lines[0].line_id
    cart = (await update_cart_item(veg, line_id=line_id, quantity=5)).cart
    assert cart.lines[0].quantity == 5 and cart.version == 2 and cart.bill.total == 5 * 343
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=3)).cart
    assert cart.lines[0].quantity == 3 and cart.version == 3
    same = (await update_cart_item(veg, dish_id="D0001", quantity=3)).cart
    assert same == cart  # no change, no version bump

    await add_to_cart(veg, dish_id="D0006")
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=0)).cart
    assert [line.dish_id for line in cart.lines] == ["D0006"] and cart.version == 5
    assert cart.restaurant is not None and cart.restaurant.id == "R001"

    cart = (await update_cart_item(veg, dish_id="D0006", quantity=0)).cart
    assert cart.lines == [] and cart.restaurant is None and cart.version == 6
    assert cart.eta_minutes is None and cart.item_count == 0 and cart.bill.total == 0
    # With the cart empty, any restaurant can be added without replace_cart.
    other = await find_dish(db, restaurant_id="R002", compatible_with=veg)
    cart = (await add_to_cart(veg, dish_id=other.id)).cart
    assert cart.restaurant is not None and cart.restaurant.id == "R002"


@pytest.mark.parametrize("q", [-1, 21])
async def test_update_quantity_limits(veg: Ctx, q: int):
    await add_to_cart(veg, dish_id="D0001")
    with pytest.raises(DomainError) as e:
        await update_cart_item(veg, dish_id="D0001", quantity=q)
    assert e.value.code == "quantity_out_of_range"
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=MAX_QTY_PER_LINE)).cart
    assert cart.lines[0].quantity == 20


async def test_update_needs_exactly_one_selector(veg: Ctx):
    added = (await add_to_cart(veg, dish_id="D0001")).cart
    for kwargs in [{}, {"line_id": added.lines[0].line_id, "dish_id": "D0001"}]:
        with pytest.raises(DomainError) as e:
            await update_cart_item(veg, quantity=1, **kwargs)  # type: ignore[arg-type]
        assert e.value.code == "invalid_input"


async def test_unknown_dish_or_line(veg: Ctx):
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D9999")
    assert e.value.code == "not_found"
    with pytest.raises(DomainError) as e:
        await update_cart_item(veg, dish_id="D0001", quantity=1)  # no cart yet
    assert e.value.code == "not_found"
    await add_to_cart(veg, dish_id="D0001")
    for kwargs in [{"line_id": "ln_000000000000000000000000"}, {"dish_id": "D0006"}]:
        with pytest.raises(DomainError) as e:
            await update_cart_item(veg, quantity=1, **kwargs)  # type: ignore[arg-type]
        assert e.value.code == "not_found"


async def test_clear_cart(veg: Ctx, db: AsyncSession):
    missing = (await clear_cart(veg)).cart
    assert missing.lines == [] and missing.restaurant is None and missing.version == 0
    assert await db.scalar(select(func.count()).select_from(Cart)) == 0

    await add_to_cart(veg, dish_id="D0001")
    await add_to_cart(veg, dish_id="D0006")
    cart = (await clear_cart(veg)).cart
    assert cart.lines == [] and cart.restaurant is None and cart.version == 3
    assert cart.bill.total == 0 and cart.eta_minutes is None and cart.item_count == 0

    again = (await clear_cart(veg)).cart  # already empty: nothing changes
    assert again == cart
    assert await db.scalar(select(func.count()).select_from(CartLine)) == 0


async def test_view_does_not_create_or_change_a_cart(veg: Ctx, db: AsyncSession):
    empty = (await view_cart(veg)).cart
    assert empty.cart_id is None and empty.version == 0 and empty.lines == []
    assert empty.restaurant is None and empty.eta_minutes is None
    assert await db.scalar(select(func.count()).select_from(Cart)) == 0

    await add_to_cart(veg, dish_id="D0001")
    first = (await view_cart(veg)).cart
    assert (await view_cart(veg)).cart == first and first.version == 1


async def test_carts_are_per_user(veg: Ctx, make_user: MakeUser):
    other = await make_user(diet="veg")
    await add_to_cart(veg, dish_id="D0001")
    assert (await view_cart(other)).cart.lines == []
    line_id = (await view_cart(veg)).cart.lines[0].line_id
    with pytest.raises(DomainError) as e:
        await update_cart_item(other, line_id=line_id, quantity=0)
    assert e.value.code == "not_found"
    await clear_cart(other)
    assert len((await view_cart(veg)).cart.lines) == 1


async def test_view_flags_a_restaurant_that_closed(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    async with catalog_patch(db, "R001", is_open=False):
        result = await view_cart(veg)
    closed = [m for m in result.messages if m.code == "restaurant_closed"]
    assert len(closed) == 1 and closed[0].severity == "recoverable"
    assert result.cart.restaurant is not None and not result.cart.restaurant.is_open
    assert result.cart.version == 1


async def test_load_active_cart(veg: Ctx):
    assert await load_active_cart(veg) is None
    await add_to_cart(veg, dish_id="D0001", quantity=2)
    await add_to_cart(veg, dish_id="D0006")
    loaded = await load_active_cart(veg, for_update=True)
    assert loaded is not None
    assert loaded.cart.user_id == veg.user_id and loaded.cart.version == 2
    assert loaded.restaurant is not None and loaded.restaurant.id == "R001"
    assert [(line.dish_id, line.quantity, dish.id) for line, dish in loaded.lines] == [
        ("D0001", 2, "D0001"),
        ("D0006", 1, "D0006"),
    ]
    assert all(isinstance(line, CartLine) and isinstance(d, Dish) for line, d in loaded.lines)


# --- carts that changed under the user ----------------------------------------------------


async def _reprice(db: AsyncSession, dish_id: str, price: int) -> None:
    """Change a dish's price inside the test transaction (rolled back with it)."""
    dish = await db.get(Dish, dish_id)
    assert dish is not None
    dish.price = price
    await db.flush()


async def test_an_over_cap_cart_can_still_shrink(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001", quantity=5)
    await add_to_cart(veg, dish_id="D0006", quantity=5)
    await _reprice(db, "D0001", 6000)  # cart is now 30000 + 1715, over the cap
    assert (await view_cart(veg)).cart.bill.total > MAX_CART_TOTAL_INR

    same = (await update_cart_item(veg, dish_id="D0001", quantity=5)).cart
    assert same.version == 2  # no-op
    with pytest.raises(DomainError) as e:
        await update_cart_item(veg, dish_id="D0006", quantity=6)
    assert e.value.code == "cart_limit_exceeded"
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=4)).cart
    assert cart.version == 3 and cart.bill.total == 24000 + 1715  # still over, but smaller
    await _reprice(db, "D0001", 7000)  # 28000 + 1715: over again
    cart = (await update_cart_item(veg, dish_id="D0006", quantity=0)).cart
    assert cart.version == 4 and [line.dish_id for line in cart.lines] == ["D0001"]
    assert cart.bill.total == 28000  # removal allowed though the rest is over the cap
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=3)).cart
    assert cart.version == 5 and cart.bill.total == 21000


async def test_rejected_first_add_leaves_no_cart(veg: Ctx, db: AsyncSession):
    await _reprice(db, "D0001", 2000)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0001", quantity=13)  # 26000
    assert e.value.code == "cart_limit_exceeded"
    assert await db.scalar(select(func.count()).select_from(Cart)) == 0


async def test_a_line_that_no_longer_fits_the_profile(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0003", quantity=2)  # Rava Upma: gluten, tree nut
    await add_to_cart(veg, dish_id="D0001")
    assert "profile_conflict" not in _codes(await view_cart(veg))
    await update_profile(veg, allergens=["peanut", "wheat"])

    result = await view_cart(veg)
    conflicts = [m for m in result.messages if m.code == "profile_conflict"]
    assert len(conflicts) == 1 and conflicts[0].severity == "requires_buyer_input"
    assert "Rava Upma" in conflicts[0].content and "gluten" in conflicts[0].content
    assert "Mysore Masala Dosa" not in conflicts[0].content

    with pytest.raises(DomainError) as e:
        await update_cart_item(veg, dish_id="D0003", quantity=3)
    assert e.value.code == "allergen_conflict"
    assert e.value.details is not None
    alts = e.value.details["safe_alternatives"]
    assert alts and all(a["compatible"] for a in alts)
    with pytest.raises(DomainError) as e:
        await add_to_cart(veg, dish_id="D0003")
    assert e.value.code == "allergen_conflict"
    assert (await view_cart(veg)).cart.version == 2

    cart = (await update_cart_item(veg, dish_id="D0003", quantity=1)).cart
    assert cart.version == 3 and cart.lines[0].quantity == 1
    # Raising a line that still fits is fine.
    cart = (await update_cart_item(veg, dish_id="D0001", quantity=2)).cart
    assert cart.version == 4
    result = await update_cart_item(veg, dish_id="D0003", quantity=0)
    assert "profile_conflict" not in _codes(result) and result.cart.version == 5


# --- concurrency --------------------------------------------------------------------------


async def test_concurrent_adds_to_one_cart_are_serialised(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        await s.commit()

    async def add(dish_id: str, quantity: int) -> None:
        async with sessionmaker() as s:
            ctx = Ctx(session=s, user_id=user_id, now=clock.now)
            await add_to_cart(ctx, dish_id=dish_id, quantity=quantity)
            await s.commit()

    # Both start with no cart: one creates it, the other must reuse it.
    await asyncio.gather(add("D0001", 2), add("D0005", 3))
    # Both add the same dish: one inserts the line, the other must raise its quantity.
    await asyncio.gather(add("D0006", 1), add("D0006", 4))

    async with sessionmaker() as s:
        ctx = Ctx(session=s, user_id=user_id, now=clock.now)
        cart = (await view_cart(ctx)).cart
        assert cart.version == 4
        assert {line.dish_id: line.quantity for line in cart.lines} == {
            "D0001": 2,
            "D0005": 3,
            "D0006": 5,
        }
        carts = await s.scalar(
            select(func.count()).select_from(Cart).where(Cart.user_id == user_id)
        )
        assert carts == 1
