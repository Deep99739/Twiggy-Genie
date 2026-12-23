from datetime import timedelta
from typing import get_args

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import Clock
from twiggy.core.audit import Outcome
from twiggy.core.types import ApprovedBy, Diet
from twiggy.db import models
from twiggy.db.models import (
    Address,
    ApiToken,
    Cart,
    CartLine,
    Dish,
    Order,
    Profile,
    Quote,
    Restaurant,
    User,
)


async def _user(db: AsyncSession, user_id: str = "u1") -> User:
    user = User(id=user_id, email=f"{user_id}@x.in")
    db.add(user)
    await db.flush()
    return user


async def _dish(db: AsyncSession) -> Dish:
    # Restaurants and dishes survive per-test truncation, so merge instead of add.
    await db.merge(
        Restaurant(
            id="R_TEST",
            name="Test Kitchen",
            city="Bengaluru",
            cuisine="South Indian",
            description_raw="Test.",
            description_clean="Test.",
            lat=12.97,
            lng=77.59,
            rating=4.5,
            price_band=2,
            is_open=True,
            open_hours="10:00-23:00",
        )
    )
    dish = await db.merge(
        Dish(
            id="D_TEST",
            restaurant_id="R_TEST",
            name="Idli Sambar",
            veg_type="veg",
            jain_friendly=True,
            spice_level=2,
            allergens=[],
            price=120,
            prep_minutes=10,
            rating=4.2,
        )
    )
    await db.flush()
    return dish


async def test_one_active_cart_per_user(db: AsyncSession):
    db.add(User(id="u1", email="a@x.in"))
    await db.flush()
    db.add(Cart(id="c1", user_id="u1", status="active", version=0))
    await db.flush()
    db.add(Cart(id="c2", user_id="u1", status="active", version=0))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_new_active_cart_after_old_one_is_ordered(db: AsyncSession):
    await _user(db)
    cart = Cart(id="c1", user_id="u1", status="active", version=0)
    db.add(cart)
    await db.flush()
    cart.status = "ordered"
    await db.flush()
    db.add(Cart(id="c2", user_id="u1", status="active", version=0))
    await db.flush()


async def test_one_line_per_dish_per_cart(db: AsyncSession):
    await _user(db)
    dish = await _dish(db)
    db.add(Cart(id="c1", user_id="u1", status="active", version=0))
    await db.flush()
    db.add(CartLine(id="ln_1", cart_id="c1", dish_id=dish.id, quantity=1))
    await db.flush()
    db.add(CartLine(id="ln_2", cart_id="c1", dish_id=dish.id, quantity=2))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_one_order_per_quote(db: AsyncSession, clock: Clock):
    await _user(db)
    dish = await _dish(db)
    db.add(Cart(id="c1", user_id="u1", status="active", version=1))
    db.add(
        Address(
            id="adr_1",
            user_id="u1",
            label="Home",
            line="1 MG Road",
            city="Bengaluru",
            lat=12.97,
            lng=77.6,
            is_default=True,
        )
    )
    await db.flush()
    db.add(
        Quote(
            id="cnf_" + "0" * 32,
            user_id="u1",
            cart_id="c1",
            cart_version=1,
            quote_hash="h",
            address_id="adr_1",
            total=150,
            requires_ack=False,
            ack_reasons=[],
            status="active",
            expires_at=clock.now() + timedelta(minutes=10),
        )
    )
    await db.flush()

    def order(order_id: str) -> Order:
        return Order(
            id=order_id,
            user_id="u1",
            restaurant_id=dish.restaurant_id,
            lines=[{"dish_id": dish.id, "quantity": 1}],
            address={"line": "1 MG Road"},
            subtotal=120,
            delivery_fee=30,
            total=150,
            prep_minutes=10,
            travel_minutes=15,
            placed_at=clock.now(),
            schedule={},
            quote_id="cnf_" + "0" * 32,
        )

    db.add(order("ord_1"))
    await db.flush()
    db.add(order("ord_2"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_one_active_quote_per_user(db: AsyncSession, clock: Clock):
    for user_id in ("u1", "u2"):
        await _user(db, user_id)
        db.add(Cart(id=f"c_{user_id}", user_id=user_id, status="active", version=1))
        db.add(
            Address(
                id=f"adr_{user_id}",
                user_id=user_id,
                label="Home",
                line="1 MG Road",
                city="Bengaluru",
                lat=12.97,
                lng=77.6,
                is_default=True,
            )
        )
    await db.flush()

    def quote(n: int, status: str, user_id: str = "u1") -> Quote:
        return Quote(
            id=f"cnf_{n:032x}",
            user_id=user_id,
            cart_id=f"c_{user_id}",
            cart_version=1,
            quote_hash="h",
            address_id=f"adr_{user_id}",
            total=150,
            requires_ack=False,
            ack_reasons=[],
            status=status,
            expires_at=clock.now() + timedelta(minutes=10),
        )

    db.add_all([quote(1, "superseded"), quote(2, "consumed"), quote(3, "active")])
    db.add(quote(4, "active", user_id="u2"))  # another user's active quote is fine
    await db.flush()
    db.add(quote(5, "active"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_token_hash_unique(db: AsyncSession):
    await _user(db)
    db.add(ApiToken(id="t1", user_id="u1", token_hash="same", kind="personal", label="cli"))
    await db.flush()
    db.add(ApiToken(id="t2", user_id="u1", token_hash="same", kind="eval", label="eval"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_email_unique_case_insensitive(db: AsyncSession):
    db.add(User(id="u1", email="A@x.in"))
    await db.flush()
    db.add(User(id="u2", email="a@x.in"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_one_default_address_per_user(db: AsyncSession):
    await _user(db, "u1")
    await _user(db, "u2")

    def address(n: int, user_id: str, is_default: bool) -> Address:
        return Address(
            id=f"adr_{n}",
            user_id=user_id,
            label="L",
            line="1 MG Road",
            city="Bengaluru",
            lat=12.97,
            lng=77.6,
            is_default=is_default,
        )

    db.add_all([address(1, "u1", True), address(2, "u1", False), address(3, "u2", True)])
    await db.flush()
    db.add(address(4, "u1", True))
    with pytest.raises(IntegrityError):
        await db.flush()


# --- status-like columns are checked by the database --------------------------------------------


def test_check_vocabularies_match_the_code():
    assert set(models.DIETS) == set(get_args(Diet))
    assert set(models.AUDIT_OUTCOMES) == set(get_args(Outcome))
    assert set(models.TOKEN_KINDS) == {"eval", "personal"}
    assert set(models.ORDER_APPROVALS) == set(get_args(ApprovedBy))


@pytest.mark.parametrize(
    ("table", "column", "good"),
    [
        ("carts", "status", models.CART_STATUSES),
        ("quotes", "status", models.QUOTE_STATUSES),
        ("profiles", "diet", models.DIETS),
        ("api_tokens", "kind", models.TOKEN_KINDS),
        ("audit_events", "outcome", models.AUDIT_OUTCOMES),
        ("chat_turns", "status", models.CHAT_TURN_STATUSES),
        ("orders", "approved_by", models.ORDER_APPROVALS),
    ],
)
async def test_status_columns_refuse_unknown_values(
    db: AsyncSession, table: str, column: str, good: tuple[str, ...]
):
    constraint = await db.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = :name AND contype = 'c'"
        ),
        {"name": f"ck_{table}_{column}"},
    )
    assert constraint is not None
    assert all(f"'{value}'" in constraint for value in good), constraint


async def test_a_typo_in_a_status_is_refused(db: AsyncSession):
    await _user(db)
    db.add(Cart(id="c1", user_id="u1", status="actve", version=1))
    with pytest.raises(IntegrityError) as e:
        await db.flush()
    assert "ck_carts_status" in str(e.value)


async def test_null_diet_passes_and_an_unknown_token_kind_does_not(db: AsyncSession):
    await _user(db)
    db.add(Profile(user_id="u1", diet=None))
    await db.flush()
    db.add(ApiToken(id="t1", user_id="u1", token_hash="h", kind="admin", label="x"))
    with pytest.raises(IntegrityError):
        await db.flush()
