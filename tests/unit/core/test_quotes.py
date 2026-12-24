import asyncio
import hashlib
import json
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import MakeUser
from tests.support import Clock, catalog_patch, find_dish
from twiggy.core.cart import add_to_cart, clear_cart, load_active_cart, view_cart
from twiggy.core.errors import DomainError
from twiggy.core.quotes import (
    PreviewResult,
    QuoteAddress,
    QuoteInput,
    QuoteLine,
    build_quote_input,
    compute_address_hash,
    compute_quote_hash,
    preview_order,
)
from twiggy.core.types import Ctx
from twiggy.core.users import add_address, create_eval_user, resolve_address, update_profile
from twiggy.db.models import Dish, Quote

PLAIN_NEXT_STEP = (
    "Nothing is ordered yet. Show the user this preview (restaurant, dishes, total, address, "
    "delivery time), ask them to confirm it, and end your turn. Call place_order with this "
    "confirmation_id only after they reply yes to this preview: a go-ahead they gave before "
    "seeing it does not count."
)
ACK_TAIL = (
    "Nothing is ordered yet. Show the user this preview with this exact total, ask them to "
    "confirm it, and end your turn. An order this large takes two replies from them: after their "
    "yes, place_order orders nothing yet and gives you one more question to ask."
)


async def _reprice(db: AsyncSession, dish_id: str, price: int) -> None:
    """Change a dish's price inside the test transaction (rolled back with it)."""
    dish = await db.get(Dish, dish_id)
    assert dish is not None
    dish.price = price
    await db.flush()


async def _quote(db: AsyncSession, quote_id: str) -> Quote:
    quote = await db.scalar(
        select(Quote).where(Quote.id == quote_id).execution_options(populate_existing=True)
    )
    assert quote is not None
    return quote


async def _preview_error(ctx: Ctx, **kwargs: object) -> DomainError:
    with pytest.raises(DomainError) as e:
        await preview_order(ctx, **kwargs)  # type: ignore[arg-type]
    return e.value


async def _quote_count(db: AsyncSession) -> int:
    return len((await db.scalars(select(Quote))).all())


# --- the happy path -----------------------------------------------------------------------


async def test_issues_a_ten_minute_id(veg: Ctx, clock: Clock):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    assert isinstance(p, PreviewResult)
    assert re.fullmatch(r"cnf_[0-9a-f]{32}", p.confirmation_id)
    assert p.expires_in_seconds == 600 and p.order_preview.bill.total == 343
    assert p.order_preview.deliver_to.city == "Bengaluru" and p.requires_acknowledgment is False
    assert p.expires_at == (clock.now() + timedelta(seconds=600)).isoformat()
    assert p.acknowledgment_reasons == []
    assert p.next_step == PLAIN_NEXT_STEP
    assert p.messages == []


async def test_preview_shape(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001", quantity=2)
    await add_to_cart(veg, dish_id="D0006")
    default = await resolve_address(veg, None)
    preview = (await preview_order(veg)).order_preview
    assert preview.restaurant.model_dump() == {"id": "R001", "name": "Chaat Hub 1"}
    assert [
        (line.dish_id, line.quantity, line.unit_price, line.line_total) for line in preview.lines
    ] == [("D0001", 2, 343, 686), ("D0006", 1, 343, 343)]
    assert all(re.fullmatch(r"ln_[0-9a-f]{24}", line.line_id) for line in preview.lines)
    assert preview.bill.model_dump() == {
        "subtotal": 1029,
        "delivery_fee": 0,
        "total": 1029,
        "currency": "INR",
    }
    assert preview.deliver_to.model_dump() == {
        "address_id": default.id,
        "label": "Home",
        "line": "Bengaluru city centre",
        "city": "Bengaluru",
    }
    cart = (await view_cart(veg)).cart
    assert preview.eta_minutes == cart.eta_minutes  # slowest dish plus travel, as in the cart
    assert preview.lines == cart.lines and preview.bill == cart.bill


async def test_stored_quote_matches_what_was_priced(veg: Ctx, db: AsyncSession, clock: Clock):
    await add_to_cart(veg, dish_id="D0001", quantity=2)
    await add_to_cart(veg, dish_id="D0006")
    p = await preview_order(veg)

    quote = await _quote(db, p.confirmation_id)
    loaded = await load_active_cart(veg)
    assert loaded is not None
    address = await resolve_address(veg, None)
    assert quote.user_id == veg.user_id and quote.cart_id == loaded.cart.id
    assert quote.cart_version == loaded.cart.version == 2
    assert quote.quote_hash == compute_quote_hash(build_quote_input(veg, loaded, address))
    assert re.fullmatch(r"[0-9a-f]{64}", quote.quote_hash)
    assert quote.address_id == address.id and quote.total == 1029
    assert quote.requires_ack is False and quote.ack_reasons == []
    assert quote.ack_challenged_at is None and quote.order_id is None
    assert quote.status == "active"
    assert quote.expires_at == clock.now() + timedelta(seconds=600)
    assert quote.expires_at.utcoffset() == timedelta(0)


async def test_preview_does_not_change_the_cart(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    loaded = await load_active_cart(veg)
    assert loaded is not None and loaded.cart.version == 1 and loaded.cart.status == "active"


async def test_build_quote_input(veg: Ctx):
    await add_to_cart(veg, dish_id="D0006")
    await add_to_cart(veg, dish_id="D0001", quantity=3)
    loaded = await load_active_cart(veg)
    assert loaded is not None
    address = await resolve_address(veg, None)
    q = build_quote_input(veg, loaded, address)
    assert q.user_id == veg.user_id and q.restaurant_id == "R001"
    assert [(line.dish_id, line.quantity, line.unit_price) for line in q.lines] == [
        ("D0001", 3, 343),
        ("D0006", 1, 343),
    ]  # sorted by dish id, not insertion order
    assert (q.delivery_fee, q.total) == (0, 1372)
    assert q.address.model_dump() == {
        "address_id": address.id,
        "label": "Home",
        "line": "Bengaluru city centre",
        "city": "Bengaluru",
        "lat": 12.968,
        "lng": 77.5871,
    }


# --- refusals -----------------------------------------------------------------------------


async def test_empty_cart(veg: Ctx, db: AsyncSession):
    assert (await _preview_error(veg)).code == "cart_empty"  # no cart at all
    await add_to_cart(veg, dish_id="D0001")
    await clear_cart(veg)
    assert (await _preview_error(veg)).code == "cart_empty"  # a cart with no lines
    assert await _quote_count(db) == 0


async def test_restaurant_closed(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    async with catalog_patch(db, "R001", is_open=False):
        error = await _preview_error(veg)
    assert error.code == "restaurant_closed"
    assert error.details == {"restaurant_id": "R001"}
    assert await _quote_count(db) == 0


async def test_rechecks_profile(veg: Ctx, db: AsyncSession):
    gluten = await db.get(Dish, "D0003")  # Rava Upma: gluten, tree nut
    assert gluten is not None and "gluten" in gluten.allergens
    await add_to_cart(veg, dish_id="D0001")
    await add_to_cart(veg, dish_id=gluten.id)
    await preview_order(veg)  # fine before the profile changes
    await update_profile(veg, allergens=["peanut", "wheat"])

    error = await _preview_error(veg)
    assert error.code == "allergen_conflict"
    assert gluten.name in error.message and "Mysore Masala Dosa" not in error.message
    assert error.details is not None
    conflicts = error.details["conflicts"]
    assert [c["dish_id"] for c in conflicts] == [gluten.id]
    assert conflicts[0]["name"] == gluten.name
    assert re.fullmatch(r"ln_[0-9a-f]{24}", conflicts[0]["line_id"])
    assert [r["code"] for r in conflicts[0]["blocked_reasons"]] == ["allergen_conflict"]
    assert "gluten" in conflicts[0]["blocked_reasons"][0]["detail"]
    assert await _quote_count(db) == 1  # only the earlier, valid preview


async def test_rechecks_diet(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="nonveg")
    meat = await find_dish(db, city="Bengaluru", veg_type="nonveg", open=True)
    await add_to_cart(ctx, dish_id=meat.id)
    await update_profile(ctx, diet="veg")
    error = await _preview_error(ctx)
    assert error.code == "diet_conflict"
    assert error.details is not None
    assert [c["dish_id"] for c in error.details["conflicts"]] == [meat.id]


async def test_foreign_address(veg: Ctx, make_user: MakeUser, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    other = await make_user(diet="veg")
    foreign = await resolve_address(other, None)
    error = await _preview_error(veg, address_id=foreign.id)
    assert error.code == "address_not_found"
    assert (await _preview_error(veg, address_id="adr_missing")).code == "address_not_found"
    assert await _quote_count(db) == 0


async def test_chosen_address_is_used(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    home = await preview_order(veg)
    office = await add_address(
        veg, label="Office", line="1 MG Road", city="Bengaluru", lat=13.35, lng=77.7
    )
    p = await preview_order(veg, address_id=office.address_id)
    assert p.order_preview.deliver_to == office
    assert (await _quote(db, p.confirmation_id)).address_id == office.address_id
    # Distance and warnings are worked out from the chosen address, not the default.
    assert p.order_preview.eta_minutes > home.order_preview.eta_minutes
    assert [m.code for m in p.messages] == ["far_restaurant"]


async def test_max_total(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")  # 343
    with pytest.raises(DomainError) as e:
        await preview_order(veg, max_total=300)
    assert e.value.code == "over_request_budget"
    assert e.value.details == {"total": 343, "max_total": 300}
    assert (await preview_order(veg, max_total=343)).order_preview.bill.total == 343
    assert (await _preview_error(veg, max_total=342)).code == "over_request_budget"
    assert (await _preview_error(veg, max_total=0)).code == "over_request_budget"
    assert (await preview_order(veg, max_total=10_000)).order_preview.bill.total == 343


@pytest.mark.parametrize("bad", [-1, True, False, 343.0, "343", [343]])
async def test_invalid_max_total(veg: Ctx, db: AsyncSession, bad: object):
    await add_to_cart(veg, dish_id="D0001")
    error = await _preview_error(veg, max_total=bad)
    assert error.code == "invalid_input"
    assert error.details is not None and error.details["field"] == "max_total"
    assert await _quote_count(db) == 0


async def test_invalid_max_total_is_checked_before_the_cart(veg: Ctx):
    assert (await _preview_error(veg, max_total=-5)).code == "invalid_input"


async def test_cart_over_the_total_cap(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    first = await preview_order(veg)
    await _reprice(db, "D0001", 25001)  # repriced after adding: now over the hard cap
    error = await _preview_error(veg)
    assert error.code == "cart_limit_exceeded"
    assert error.details == {"total": 25001, "limit": 25000}
    # The cap is checked before the request's own budget.
    assert (await _preview_error(veg, max_total=100)).code == "cart_limit_exceeded"
    assert await _quote_count(db) == 1
    assert (await _quote(db, first.confirmation_id)).status == "active"

    await _reprice(db, "D0001", 25000)  # exactly at the cap is allowed
    p = await preview_order(veg)
    assert p.order_preview.bill.total == 25000 and p.acknowledgment_reasons == ["above_2000"]


async def test_naive_clock_is_refused(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    naive = Ctx(session=veg.session, user_id=veg.user_id, now=lambda: datetime(2026, 12, 21))
    with pytest.raises(ValueError, match="timezone"):
        await preview_order(naive)
    assert await _quote_count(db) == 0


# --- acknowledgment -----------------------------------------------------------------------


async def test_ack_above_2000_not_at_2000(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    await _reprice(db, "D0001", 2000)
    at = await preview_order(veg)
    assert at.order_preview.bill.total == 2000
    assert at.requires_acknowledgment is False and at.acknowledgment_reasons == []
    assert at.next_step == PLAIN_NEXT_STEP

    await _reprice(db, "D0001", 2001)
    above = await preview_order(veg)
    assert above.order_preview.bill.total == 2001
    assert above.requires_acknowledgment is True
    assert above.acknowledgment_reasons == ["above_2000"]
    assert above.next_step == f"Total ₹2,001 is above ₹2,000. {ACK_TAIL}"
    quote = await _quote(db, above.confirmation_id)
    assert quote.requires_ack is True and quote.ack_reasons == ["above_2000"]
    assert quote.ack_challenged_at is None


async def test_ack_above_profile_budget(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="veg", budget=500)
    await add_to_cart(ctx, dish_id="D0001", quantity=2)  # 686
    p = await preview_order(ctx)
    assert p.requires_acknowledgment is True
    assert p.acknowledgment_reasons == ["above_profile_budget"]
    assert p.next_step == f"Total ₹686 is above the user's ₹500 budget. {ACK_TAIL}"
    quote = await _quote(db, p.confirmation_id)
    assert quote.requires_ack is True and quote.ack_reasons == ["above_profile_budget"]


async def test_total_equal_to_budget_needs_no_ack(make_user: MakeUser):
    ctx = await make_user(diet="veg", budget=686)
    await add_to_cart(ctx, dish_id="D0001", quantity=2)
    p = await preview_order(ctx)
    assert p.requires_acknowledgment is False and p.acknowledgment_reasons == []


async def test_ack_both_reasons(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="veg", budget=1500)
    await add_to_cart(ctx, dish_id="D0001", quantity=8)  # 2744
    p = await preview_order(ctx)
    assert p.requires_acknowledgment is True
    assert p.acknowledgment_reasons == ["above_2000", "above_profile_budget"]
    assert p.next_step == (f"Total ₹2,744 is above ₹2,000 and the user's ₹1,500 budget. {ACK_TAIL}")
    quote = await _quote(db, p.confirmation_id)
    assert quote.ack_reasons == ["above_2000", "above_profile_budget"]


async def test_budget_change_after_adding_is_used(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    assert (await preview_order(veg)).requires_acknowledgment is False
    await update_profile(veg, budget=300)
    p = await preview_order(veg)
    assert p.acknowledgment_reasons == ["above_profile_budget"]


# --- superseding --------------------------------------------------------------------------


async def test_new_preview_supersedes_old(veg: Ctx, make_user: MakeUser, db: AsyncSession):
    other = await make_user(diet="veg")
    await add_to_cart(other, dish_id="D0001")
    others = await preview_order(other)

    await add_to_cart(veg, dish_id="D0001")
    first = await preview_order(veg)
    second = await preview_order(veg)
    assert first.confirmation_id != second.confirmation_id
    assert (await _quote(db, first.confirmation_id)).status == "superseded"
    assert (await _quote(db, second.confirmation_id)).status == "active"
    # Another user's quote is untouched.
    assert (await _quote(db, others.confirmation_id)).status == "active"

    third = await preview_order(veg)
    statuses = {q.id: q.status for q in (await db.scalars(select(Quote))).all()}
    assert statuses == {
        others.confirmation_id: "active",
        first.confirmation_id: "superseded",
        second.confirmation_id: "superseded",
        third.confirmation_id: "active",
    }


async def test_a_refused_preview_supersedes_nothing(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    first = await preview_order(veg)
    await _preview_error(veg, max_total=1)
    assert (await _quote(db, first.confirmation_id)).status == "active"


async def test_concurrent_previews_leave_one_active_quote(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        await add_to_cart(Ctx(session=s, user_id=user_id, now=clock.now), dish_id="D0001")
        await s.commit()

    async def preview() -> str:
        async with sessionmaker() as s:
            p = await preview_order(Ctx(session=s, user_id=user_id, now=clock.now))
            await s.commit()
            return p.confirmation_id

    ids = await asyncio.gather(preview(), preview())
    async with sessionmaker() as s:
        rows = (await s.scalars(select(Quote).where(Quote.user_id == user_id))).all()
    assert {q.id for q in rows} == set(ids)
    assert sorted(q.status for q in rows) == ["active", "superseded"]


# --- messages -----------------------------------------------------------------------------


async def test_untracked_allergens_are_passed_through(make_user: MakeUser):
    ctx = await make_user(diet="veg", allergens=["kiwi"])
    await add_to_cart(ctx, dish_id="D0001")
    p = await preview_order(ctx)
    untracked = [m for m in p.messages if m.code == "allergen_untracked"]
    assert len(untracked) == 1 and untracked[0].severity == "requires_buyer_review"
    assert "kiwi" in untracked[0].content


async def test_far_restaurant_is_passed_through(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    # The far side of the same city: long, but still a delivery.
    home = await resolve_address(veg, None)
    home.lat += 0.3
    await db.flush()
    p = await preview_order(veg)
    far = [m for m in p.messages if m.code == "far_restaurant"]
    assert len(far) == 1 and far[0].severity == "requires_buyer_review"


# --- the hash -----------------------------------------------------------------------------


def _address(**overrides: object) -> QuoteAddress:
    values: dict[str, object] = {
        "address_id": "adr_a",
        "label": "Home",
        "line": "Bengaluru city centre",
        "city": "Bengaluru",
        "lat": 12.968,
        "lng": 77.5871,
        **overrides,
    }
    return QuoteAddress(**values)  # type: ignore[arg-type]


def _input(**overrides: object) -> QuoteInput:
    values: dict[str, object] = {
        "user_id": "usr_a",
        "restaurant_id": "R001",
        "lines": [
            QuoteLine(dish_id="D0002", quantity=1, unit_price=200),
            QuoteLine(dish_id="D0001", quantity=2, unit_price=343),
        ],
        "address": _address(),
        "delivery_fee": 0,
        "total": 886,
        **overrides,
    }
    return QuoteInput(**values)  # type: ignore[arg-type]


def test_hash_is_order_independent_and_sensitive():
    base = compute_quote_hash(_input())
    assert re.fullmatch(r"[0-9a-f]{64}", base)
    reordered = _input(
        lines=[
            QuoteLine(dish_id="D0001", quantity=2, unit_price=343),
            QuoteLine(dish_id="D0002", quantity=1, unit_price=200),
        ]
    )
    assert compute_quote_hash(reordered) == base
    changed = [
        _input(
            lines=[
                QuoteLine(dish_id="D0002", quantity=2, unit_price=200),
                QuoteLine(dish_id="D0001", quantity=2, unit_price=343),
            ]
        ),
        _input(
            lines=[
                QuoteLine(dish_id="D0002", quantity=1, unit_price=201),
                QuoteLine(dish_id="D0001", quantity=2, unit_price=343),
            ]
        ),
        _input(lines=[QuoteLine(dish_id="D0001", quantity=2, unit_price=343)]),
        _input(address=_address(address_id="adr_b")),
        _input(address=_address(label="Flat")),
        _input(address=_address(line="Pune city centre")),
        _input(address=_address(city="Pune")),
        _input(address=_address(lat=18.5204)),
        _input(address=_address(lng=73.8567)),
        _input(user_id="usr_b"),
        _input(restaurant_id="R002"),
        _input(delivery_fee=10),
        _input(total=887),
    ]
    hashes = {compute_quote_hash(q) for q in changed}
    assert base not in hashes and len(hashes) == len(changed)


def test_hash_is_sha256_of_canonical_json():
    canonical = {
        "address": {
            "address_id": "adr_a",
            "city": "Bengaluru",
            "label": "Home",
            "lat": 12.968,
            "line": "Bengaluru city centre",
            "lng": 77.5871,
        },
        "delivery_fee": 0,
        "lines": [
            {"dish_id": "D0001", "quantity": 2, "unit_price": 343},
            {"dish_id": "D0002", "quantity": 1, "unit_price": 200},
        ],
        "restaurant_id": "R001",
        "total": 886,
        "user_id": "usr_a",
    }
    text = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    assert compute_quote_hash(_input()) == hashlib.sha256(text.encode()).hexdigest()


def test_hash_rounds_coordinates_to_six_places():
    base = compute_quote_hash(_input())
    noisy = _input(address=_address(lat=12.968 + 1e-9, lng=77.5871 - 1e-9))
    assert compute_quote_hash(noisy) == base
    moved = _input(address=_address(lat=12.968 + 1e-5))
    assert compute_quote_hash(moved) != base


def test_address_hash_covers_only_the_address():
    base = compute_address_hash(_address())
    assert re.fullmatch(r"[0-9a-f]{64}", base)
    assert compute_address_hash(_input(total=1).address) == base
    assert compute_address_hash(_address(line="FC Road")) != base


async def test_stored_quote_binds_the_address_contents(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    quote = await _quote(db, p.confirmation_id)
    address = await resolve_address(veg, None)
    assert quote.address_hash == compute_address_hash(
        QuoteAddress(
            address_id=address.id,
            label=address.label,
            line=address.line,
            city=address.city,
            lat=address.lat,
            lng=address.lng,
        )
    )


async def test_hash_changes_when_the_cart_is_repriced(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    first = await _quote(db, (await preview_order(veg)).confirmation_id)
    await _reprice(db, "D0001", 350)
    second = await _quote(db, (await preview_order(veg)).confirmation_id)
    assert first.cart_version == second.cart_version  # the cart did not change...
    assert first.quote_hash != second.quote_hash  # ...but the price did
    assert second.total == 350
