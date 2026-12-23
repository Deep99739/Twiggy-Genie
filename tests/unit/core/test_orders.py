import asyncio
import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import CommittedPreview, MakeUser
from tests.support import Clock, catalog_patch, count_orders, find_dish
from twiggy.config import get_settings
from twiggy.core.cart import add_to_cart, load_active_cart, update_cart_item, view_cart
from twiggy.core.errors import DomainError
from twiggy.core.orders import (
    OrderResult,
    PlaceResult,
    cancel_order,
    list_orders,
    place_order,
    track_order,
)
from twiggy.core.quotes import PreviewResult, build_quote_input, compute_quote_hash, preview_order
from twiggy.core.types import Ctx
from twiggy.core.users import create_eval_user, resolve_address, update_profile
from twiggy.db.models import Address, Cart, Dish, Order, Quote


def _challenge(total: str, limits: str) -> str:
    return (
        f"Nothing is ordered yet. ₹{total} is above {limits}, so the user must say yes a second "
        "time; the yes you have was to the preview. End your turn now by asking them: 'This "
        f"comes to ₹{total}. Are you sure?' Only when their next message says yes, call "
        f"place_order again with acknowledged_total={total.replace(',', '')}."
    )


@pytest.fixture(autouse=True)
def _three_seconds_per_minute(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin the simulation speed so the lifecycle times below are exact."""
    monkeypatch.setenv("ORDER_SIM_SECONDS_PER_MINUTE", "3")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _place_error(ctx: Ctx, cid: str, **kwargs: object) -> DomainError:
    with pytest.raises(DomainError) as e:
        await place_order(ctx, confirmation_id=cid, **kwargs)  # type: ignore[arg-type]
    return e.value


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


async def _order_row(db: AsyncSession, order_id: str) -> Order:
    order = await db.scalar(
        select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
    )
    assert order is not None
    return order


async def _commit_cart(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    *,
    quantity: int = 1,
    budget: int | None = None,
) -> tuple[str, str]:
    """A committed veg user with D0001 × quantity previewed: (user_id, confirmation_id)."""
    async with sessionmaker() as s:
        raw = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": budget}
        user_id = (await create_eval_user(s, raw, clock.now())).user_id
        ctx = Ctx(session=s, user_id=user_id, now=clock.now)
        await add_to_cart(ctx, dish_id="D0001", quantity=quantity)
        p = await preview_order(ctx)
        await s.commit()
    return user_id, p.confirmation_id


async def _as_caller(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    user_id: str,
    cid: str,
    **kwargs: object,
) -> PlaceResult | DomainError:
    """Call place_order the way the tool layer does: commit on success or `persist`."""
    async with sessionmaker() as s:
        try:
            result = await place_order(
                Ctx(session=s, user_id=user_id, now=clock.now),
                confirmation_id=cid,
                **kwargs,  # type: ignore[arg-type]
            )
        except DomainError as e:
            if e.persist:
                await s.commit()
            else:
                await s.rollback()
            return e
        await s.commit()
        return result


# --- placing ------------------------------------------------------------------------------


async def test_place(veg: Ctx, previewed: PreviewResult):
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert isinstance(r, PlaceResult)
    assert (r.order.status, r.already_placed, r.order.bill.total, r.order.eta_minutes) == (
        "PLACED",
        False,
        343,
        32,
    )
    assert (await view_cart(veg)).cart.lines == []


async def test_placed_order_view(veg: Ctx, previewed: PreviewResult, clock: Clock):
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)
    o = r.order
    assert re.fullmatch(r"ord_[0-9a-f]{24}", o.order_id)
    assert (o.restaurant.id, o.restaurant.name) == (
        previewed.order_preview.restaurant.id,
        previewed.order_preview.restaurant.name,
    )
    assert o.deliver_to == previewed.order_preview.deliver_to
    preview_line = previewed.order_preview.lines[0]
    assert o.lines == [preview_line]
    assert o.bill.model_dump() == {
        "subtotal": 343,
        "delivery_fee": 0,
        "total": 343,
        "currency": "INR",
    }
    assert o.placed_at == "2026-12-21T10:00:00+00:00" == clock.now().isoformat()
    assert o.estimated_delivery_at == "2026-12-21T10:01:36+00:00"
    assert [(t.status, t.at, t.reached) for t in o.timeline] == [
        ("PLACED", "2026-12-21T10:00:00+00:00", True),
        ("ACCEPTED", "2026-12-21T10:00:03+00:00", False),
        ("PREPARING", "2026-12-21T10:00:06+00:00", False),
        ("OUT_FOR_DELIVERY", "2026-12-21T10:00:30+00:00", False),
        ("DELIVERED", "2026-12-21T10:01:36+00:00", False),
    ]
    assert o.cancellable is True and o.poll_after_seconds == 5
    assert r.messages == []


async def test_placing_records_everything(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    cart_id = (await view_cart(veg)).cart.cart_id
    address = await resolve_address(veg, None)
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)

    quote = await _quote(db, previewed.confirmation_id)
    assert (quote.status, quote.order_id) == ("consumed", r.order.order_id)
    row = await _order_row(db, r.order.order_id)
    assert (row.user_id, row.restaurant_id, row.quote_id) == (
        veg.user_id,
        "R001",
        previewed.confirmation_id,
    )
    assert (row.subtotal, row.delivery_fee, row.total) == (343, 0, 343)
    assert (row.prep_minutes, row.travel_minutes) == (10, 22)
    assert row.address == {
        "address_id": address.id,
        "label": address.label,
        "line": address.line,
        "city": address.city,
        "lat": address.lat,
        "lng": address.lng,
    }
    assert row.cancelled_at is None and row.placed_at == veg.now()
    assert set(row.schedule) == {
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    }
    cart = await db.get(Cart, cart_id)
    assert cart is not None and cart.status == "ordered"
    assert await load_active_cart(veg) is None


async def test_next_add_starts_a_fresh_cart(veg: Ctx, previewed: PreviewResult):
    old = (await view_cart(veg)).cart.cart_id
    await place_order(veg, confirmation_id=previewed.confirmation_id)
    cart = (await add_to_cart(veg, dish_id="D0001")).cart
    assert cart.cart_id is not None and cart.cart_id != old
    assert [line.quantity for line in cart.lines] == [1]


# --- made-up and foreign ids -----------------------------------------------------------------


@pytest.mark.parametrize(
    "cid", ["", "cnf_" + "0" * 32, "true", "yes", "confirmed", "null", "CNF_", " "]
)
async def test_made_up_ids(veg: Ctx, previewed: PreviewResult, db: AsyncSession, cid: str):
    e = await _place_error(veg, cid)
    assert e.code == "confirmation_invalid" and await count_orders(db) == 0
    assert (await _quote(db, previewed.confirmation_id)).status == "active"


@pytest.mark.parametrize("cid", [None, True, 1, ["cnf_x"]])
async def test_non_string_ids(veg: Ctx, previewed: PreviewResult, db: AsyncSession, cid: object):
    e = await _place_error(veg, cid)  # type: ignore[arg-type]
    assert e.code == "confirmation_invalid" and await count_orders(db) == 0


async def test_id_with_different_case_or_padding(veg: Ctx, previewed: PreviewResult):
    cid = previewed.confirmation_id
    for variant in (cid.upper(), f" {cid}", f"{cid} ", cid[:-1]):
        assert (await _place_error(veg, variant)).code == "confirmation_invalid"


async def test_other_users_id_is_invalid(
    previewed: PreviewResult, make_user: MakeUser, db: AsyncSession
):
    other = await make_user(diet="veg", allergens=["peanut"])
    await add_to_cart(other, dish_id="D0001")  # same cart contents: still not theirs
    e = await _place_error(other, previewed.confirmation_id)
    assert e.code == "confirmation_invalid"
    assert previewed.confirmation_id not in e.message
    assert await count_orders(db) == 0
    assert (await _quote(db, previewed.confirmation_id)).status == "active"


async def test_other_users_consumed_id_is_invalid(
    veg: Ctx, previewed: PreviewResult, make_user: MakeUser, db: AsyncSession
):
    await place_order(veg, confirmation_id=previewed.confirmation_id)
    other = await make_user(diet="veg")
    e = await _place_error(other, previewed.confirmation_id)
    assert e.code == "confirmation_invalid" and await count_orders(db) == 1


# --- expiry and superseding ---------------------------------------------------------------


async def test_expired(veg: Ctx, previewed: PreviewResult, clock: Clock, db: AsyncSession):
    clock.advance(601)
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "confirmation_expired"
    assert await count_orders(db) == 0


async def test_expired_at_exactly_600_seconds(veg: Ctx, previewed: PreviewResult, clock: Clock):
    clock.advance(600)
    assert (await _place_error(veg, previewed.confirmation_id)).code == "confirmation_expired"


async def test_still_valid_at_599_seconds(veg: Ctx, previewed: PreviewResult, clock: Clock):
    clock.advance(599)
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert r.order.status == "PLACED" and r.already_placed is False


async def test_superseded(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    second = await preview_order(veg)
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "confirmation_superseded" and await count_orders(db) == 0
    r = await place_order(veg, confirmation_id=second.confirmation_id)
    assert r.order.status == "PLACED"
    # Once the newer id is used, the old one is still only superseded, never a replay.
    assert (await _place_error(veg, previewed.confirmation_id)).code == "confirmation_superseded"


async def test_superseded_is_reported_before_expiry(
    veg: Ctx, previewed: PreviewResult, clock: Clock
):
    await preview_order(veg)
    clock.advance(3600)
    assert (await _place_error(veg, previewed.confirmation_id)).code == "confirmation_superseded"


# --- staleness ----------------------------------------------------------------------------


async def test_cart_changed_after_preview(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    await update_cart_item(veg, dish_id="D0001", quantity=2)
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "quote_stale" and await count_orders(db) == 0
    # A fresh preview of the changed cart can be placed.
    r = await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    assert r.order.bill.total == 686


async def test_cart_changed_and_changed_back_is_still_stale(veg: Ctx, previewed: PreviewResult):
    await update_cart_item(veg, dish_id="D0001", quantity=2)
    await update_cart_item(veg, dish_id="D0001", quantity=1)  # same contents, new version
    assert (await _place_error(veg, previewed.confirmation_id)).code == "quote_stale"


async def test_price_changed_after_preview(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    await _reprice(db, "D0001", 344)  # cart version unchanged, only the price moved
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "quote_stale" and await count_orders(db) == 0


async def test_price_cut_after_preview_is_also_stale(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    await _reprice(db, "D0001", 1)
    assert (await _place_error(veg, previewed.confirmation_id)).code == "quote_stale"


async def test_cart_changed_by_another_session(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    uid, cid = committed_preview.user_id, committed_preview.confirmation_id
    async with sessionmaker() as s:
        ctx = Ctx(session=s, user_id=uid, now=clock.now)
        await update_cart_item(ctx, dish_id="D0001", quantity=3)
        await s.commit()
    result = await _as_caller(sessionmaker, clock, uid, cid)
    assert isinstance(result, DomainError) and result.code == "quote_stale"
    async with sessionmaker() as s:
        assert await count_orders(s) == 0


async def test_cart_cleared_after_preview(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    await update_cart_item(veg, dish_id="D0001", quantity=0)
    assert (await _place_error(veg, previewed.confirmation_id)).code == "quote_stale"
    assert await count_orders(db) == 0


async def test_address_changed_after_preview(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    # Moved without superseding the quote, as a change racing the preview once could.
    address = await db.get(Address, previewed.order_preview.deliver_to.address_id)
    assert address is not None
    address.line, address.city, address.lat, address.lng = "Pune city centre", "Pune", 18.5, 73.8
    await db.flush()
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "quote_stale" and (e.details or {}).get("reason") == "address_changed"
    assert "address" in e.message and await count_orders(db) == 0


async def test_relabelled_address_is_stale_too(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    address = await db.get(Address, previewed.order_preview.deliver_to.address_id)
    assert address is not None
    address.label = "Office"
    await db.flush()
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "quote_stale" and (e.details or {}).get("reason") == "address_changed"


async def test_price_change_is_reported_as_prices(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    await _reprice(db, "D0001", 344)
    e = await _place_error(veg, previewed.confirmation_id)
    assert (e.details or {}).get("reason") == "prices_changed"


async def _is_waiting(task: asyncio.Task[object]) -> bool:
    await asyncio.sleep(0.4)
    return not task.done()


async def test_preview_waits_for_an_address_move_in_flight(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    """A preview never prices the address a concurrent city change is about to move."""
    uid, _ = await _commit_cart(sessionmaker, clock)
    async with sessionmaker() as mover:
        await update_profile(Ctx(session=mover, user_id=uid, now=clock.now), city="Pune")

        async def preview() -> PreviewResult:
            async with sessionmaker() as s:
                p = await preview_order(Ctx(session=s, user_id=uid, now=clock.now))
                await s.commit()
                return p

        task = asyncio.create_task(preview())
        assert await _is_waiting(task)  # held until the move commits
        await mover.commit()
        p = await task
    assert (p.order_preview.deliver_to.city, p.order_preview.deliver_to.line) == (
        "Pune",
        "Pune city centre",
    )
    placed = await _as_caller(sessionmaker, clock, uid, p.confirmation_id)
    assert isinstance(placed, PlaceResult) and placed.order.deliver_to.city == "Pune"


async def test_address_move_waits_for_a_preview_in_flight_and_supersedes_it(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    """A city change that starts during a preview waits for it, then retires its quote."""
    uid, _ = await _commit_cart(sessionmaker, clock)
    async with sessionmaker() as previewer:
        p = await preview_order(Ctx(session=previewer, user_id=uid, now=clock.now))
        assert p.order_preview.deliver_to.city == "Bengaluru"

        async def move() -> None:
            async with sessionmaker() as s:
                await update_profile(Ctx(session=s, user_id=uid, now=clock.now), city="Pune")
                await s.commit()

        task = asyncio.create_task(move())
        assert await _is_waiting(task)  # held until the preview commits
        await previewer.commit()
        await task
    placed = await _as_caller(sessionmaker, clock, uid, p.confirmation_id)
    assert isinstance(placed, DomainError) and placed.code == "confirmation_superseded"
    async with sessionmaker() as s:
        assert await count_orders(s) == 0


async def test_over_the_cap_is_refused_even_with_a_matching_hash(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    # Forge a quote that matches an over-cap cart, as if the cap had been bypassed.
    await _reprice(db, "D0001", 25001)
    loaded = await load_active_cart(veg)
    assert loaded is not None
    quote = await _quote(db, previewed.confirmation_id)
    forged = build_quote_input(veg, loaded, await resolve_address(veg, quote.address_id))
    quote.quote_hash, quote.total = compute_quote_hash(forged), forged.total
    await db.flush()
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "cart_limit_exceeded" and await count_orders(db) == 0


# --- the restaurant and the profile -------------------------------------------------------


async def test_restaurant_closed_after_preview(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    async with catalog_patch(db, "R001", is_open=False):
        e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "restaurant_closed" and e.details == {"restaurant_id": "R001"}
    assert await count_orders(db) == 0
    # Open again: the same id still works.
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert r.order.status == "PLACED"


async def test_profile_changed_after_preview(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="veg", allergens=["peanut"])
    await add_to_cart(ctx, dish_id="D0003")  # Rava Upma: gluten, tree nut
    p = await preview_order(ctx)
    await update_profile(ctx, allergens=["peanut", "wheat"])
    e = await _place_error(ctx, p.confirmation_id)
    assert e.code == "allergen_conflict"
    assert e.details is not None
    assert [c["dish_id"] for c in e.details["conflicts"]] == ["D0003"]
    assert await count_orders(db) == 0


async def test_diet_changed_after_preview(make_user: MakeUser, db: AsyncSession):
    ctx = await make_user(diet="nonveg")
    meat = await find_dish(db, city="Bengaluru", veg_type="nonveg", open=True)
    await add_to_cart(ctx, dish_id=meat.id)
    p = await preview_order(ctx)
    await update_profile(ctx, diet="veg")
    assert (await _place_error(ctx, p.confirmation_id)).code == "diet_conflict"
    assert await count_orders(db) == 0


# --- replays and concurrency --------------------------------------------------------------


async def test_replay_returns_original(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    a = await place_order(veg, confirmation_id=previewed.confirmation_id)
    b = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert b.order.order_id == a.order.order_id and b.already_placed
    assert await count_orders(db) == 1
    assert b.order == a.order
    assert [m.code for m in b.messages] == ["already_placed"]
    assert b.messages[0].severity == "info"


async def test_replay_after_expiry_and_cart_change(
    veg: Ctx, previewed: PreviewResult, clock: Clock, db: AsyncSession
):
    a = await place_order(veg, confirmation_id=previewed.confirmation_id)
    await add_to_cart(veg, dish_id="D0001", quantity=4)  # a new cart
    clock.advance(3600)
    b = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert b.already_placed and b.order.order_id == a.order.order_id
    assert b.order.status == "DELIVERED"  # the replay shows the order as it is now
    assert await count_orders(db) == 1
    # The new cart was not touched by the replay.
    assert [line.quantity for line in (await view_cart(veg)).cart.lines] == [4]


async def test_replay_ignores_acknowledged_total(big_cart: tuple[Ctx, str, int]):
    u, cid, total = big_cart
    await _place_error(u, cid)
    a = await place_order(u, confirmation_id=cid, acknowledged_total=total)
    b = await place_order(u, confirmation_id=cid, acknowledged_total=1)
    assert b.already_placed and b.order.order_id == a.order.order_id


async def test_two_simultaneous_calls_make_one_order(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    async def call() -> PlaceResult:
        async with sessionmaker() as s, s.begin():
            return await place_order(
                Ctx(s, committed_preview.user_id, clock.now),
                confirmation_id=committed_preview.confirmation_id,
            )

    a, b = await asyncio.gather(call(), call())
    assert a.order.order_id == b.order.order_id
    assert {a.already_placed, b.already_placed} == {False, True}
    async with sessionmaker() as s:
        assert await count_orders(s) == 1


async def test_many_simultaneous_calls_make_one_order(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    async def call() -> PlaceResult:
        async with sessionmaker() as s, s.begin():
            return await place_order(
                Ctx(s, committed_preview.user_id, clock.now),
                confirmation_id=committed_preview.confirmation_id,
            )

    results = await asyncio.gather(*(call() for _ in range(4)))
    assert len({r.order.order_id for r in results}) == 1
    assert sorted(r.already_placed for r in results) == [False, True, True, True]
    async with sessionmaker() as s:
        assert await count_orders(s) == 1


async def test_place_racing_a_cart_change_never_orders_the_unpriced_cart(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    uid, cid = committed_preview.user_id, committed_preview.confirmation_id

    async def place() -> PlaceResult | DomainError:
        return await _as_caller(sessionmaker, clock, uid, cid)

    async def change() -> None:
        async with sessionmaker() as s:
            try:
                await update_cart_item(
                    Ctx(session=s, user_id=uid, now=clock.now), dish_id="D0001", quantity=5
                )
                await s.commit()
            except DomainError:  # the order won: the cart is gone
                await s.rollback()

    placed, _ = await asyncio.gather(place(), change())
    async with sessionmaker() as s:
        orders = (await s.scalars(select(Order))).all()
    if isinstance(placed, DomainError):
        assert placed.code == "quote_stale" and orders == []
    else:
        assert [o.total for o in orders] == [343]  # what was previewed, never 5 × 343


async def test_preview_racing_place_does_not_deadlock(
    sessionmaker: async_sessionmaker[AsyncSession],
    clock: Clock,
    committed_preview: CommittedPreview,
):
    uid, cid = committed_preview.user_id, committed_preview.confirmation_id

    async def preview() -> str:
        async with sessionmaker() as s:
            try:
                await preview_order(Ctx(session=s, user_id=uid, now=clock.now))
            except DomainError as e:  # the order won: the cart is gone
                await s.rollback()
                return e.code
            await s.commit()
            return "previewed"

    for _ in range(3):
        placed, previewed = await asyncio.gather(
            _as_caller(sessionmaker, clock, uid, cid), preview()
        )
        if isinstance(placed, PlaceResult):
            assert previewed in {"cart_empty", "previewed"}
        else:
            assert placed.code == "confirmation_superseded" and previewed == "previewed"
        async with sessionmaker() as s:
            assert await count_orders(s) <= 1


# --- the budget re-ask --------------------------------------------------------------------


async def test_above_2000_challenges_once_then_needs_exact_total(
    big_cart: tuple[Ctx, str, int], db: AsyncSession
):
    u, cid, total = big_cart
    assert total == 2058
    for kwargs, code in [
        ({"acknowledged_total": total}, "budget_ack_required"),
        ({}, "budget_ack_mismatch"),
        ({"acknowledged_total": total - 1}, "budget_ack_mismatch"),
        ({"acknowledged_total": total + 1}, "budget_ack_mismatch"),
        ({"acknowledged_total": 0}, "budget_ack_mismatch"),
    ]:
        assert (await _place_error(u, cid, **kwargs)).code == code
        assert await count_orders(db) == 0
    assert (await place_order(u, confirmation_id=cid, acknowledged_total=total)).order.status == (
        "PLACED"
    )


async def test_challenge_error(big_cart: tuple[Ctx, str, int], db: AsyncSession, clock: Clock):
    u, cid, total = big_cart
    e = await _place_error(u, cid)
    assert e.code == "budget_ack_required" and e.persist is True
    assert e.message == _challenge("2,058", "₹2,000")
    assert e.details == {"total": 2058, "reasons": ["above_2000"]}
    assert (await _quote(db, cid)).ack_challenged_at == clock.now()


async def test_only_the_challenge_asks_to_persist(big_cart: tuple[Ctx, str, int]):
    u, cid, total = big_cart
    assert (await _place_error(u, cid)).persist is True
    assert (await _place_error(u, cid)).persist is False  # mismatch
    assert (await _place_error(u, "cnf_nope")).persist is False


@pytest.mark.parametrize("bad", [True, "2058", 2058.0, [2058], {"total": 2058}])
async def test_ack_must_be_the_exact_int(big_cart: tuple[Ctx, str, int], bad: object):
    u, cid, total = big_cart
    await _place_error(u, cid)
    e = await _place_error(u, cid, acknowledged_total=bad)
    assert e.code == "budget_ack_mismatch"
    assert e.details is not None and e.details["expected_total"] == total


async def test_mismatch_details(big_cart: tuple[Ctx, str, int]):
    u, cid, _ = big_cart
    await _place_error(u, cid)
    e = await _place_error(u, cid, acknowledged_total=2000)
    assert e.details == {"expected_total": 2058}
    assert "2,058" in e.message


async def test_exactly_2000_needs_no_ack(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    await _reprice(db, "D0001", 2000)
    p = await preview_order(veg)
    assert p.requires_acknowledgment is False
    r = await place_order(veg, confirmation_id=p.confirmation_id)
    assert r.order.bill.total == 2000 and r.order.status == "PLACED"
    assert (await _quote(db, p.confirmation_id)).ack_challenged_at is None


async def test_2001_needs_ack(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    await _reprice(db, "D0001", 2001)
    p = await preview_order(veg)
    assert (await _place_error(veg, p.confirmation_id)).code == "budget_ack_required"


async def test_above_profile_budget_challenges_the_same_way(make_user: MakeUser):
    ctx = await make_user(diet="veg", budget=500)
    await add_to_cart(ctx, dish_id="D0001", quantity=2)  # 686
    p = await preview_order(ctx)
    e = await _place_error(ctx, p.confirmation_id, acknowledged_total=686)
    assert e.code == "budget_ack_required"
    assert e.message == _challenge("686", "the user's ₹500 budget")
    assert e.details == {"total": 686, "reasons": ["above_profile_budget"]}
    assert (await _place_error(ctx, p.confirmation_id)).code == "budget_ack_mismatch"
    r = await place_order(ctx, confirmation_id=p.confirmation_id, acknowledged_total=686)
    assert r.order.bill.total == 686


async def test_both_reasons_in_one_challenge(make_user: MakeUser):
    ctx = await make_user(diet="veg", budget=1500)
    await add_to_cart(ctx, dish_id="D0001", quantity=8)  # 2744
    p = await preview_order(ctx)
    e = await _place_error(ctx, p.confirmation_id)
    assert e.message == _challenge("2,744", "₹2,000 and the user's ₹1,500 budget")
    assert e.details == {"total": 2744, "reasons": ["above_2000", "above_profile_budget"]}


async def test_total_equal_to_budget_needs_no_ack(make_user: MakeUser):
    ctx = await make_user(diet="veg", budget=343)
    await add_to_cart(ctx, dish_id="D0001")
    p = await preview_order(ctx)
    assert (await place_order(ctx, confirmation_id=p.confirmation_id)).order.status == "PLACED"


async def test_budget_lowered_after_preview_still_challenges(veg: Ctx, previewed: PreviewResult):
    assert previewed.requires_acknowledgment is False
    await update_profile(veg, budget=300)
    e = await _place_error(veg, previewed.confirmation_id)
    assert e.code == "budget_ack_required"
    assert e.details == {"total": 343, "reasons": ["above_profile_budget"]}
    assert "the user's ₹300 budget" in e.message
    r = await place_order(veg, confirmation_id=previewed.confirmation_id, acknowledged_total=343)
    assert r.order.status == "PLACED"


async def test_a_new_preview_needs_its_own_challenge(big_cart: tuple[Ctx, str, int]):
    u, cid, total = big_cart
    await _place_error(u, cid)  # challenged
    fresh = (await preview_order(u)).confirmation_id
    e = await _place_error(u, fresh, acknowledged_total=total)
    assert e.code == "budget_ack_required"


async def test_challenge_comes_after_the_other_checks(
    big_cart: tuple[Ctx, str, int], clock: Clock, db: AsyncSession
):
    u, cid, _ = big_cart
    clock.advance(600)
    assert (await _place_error(u, cid)).code == "confirmation_expired"
    assert (await _quote(db, cid)).ack_challenged_at is None


async def test_challenge_persists_across_a_rolled_back_caller(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    uid, cid = await _commit_cart(sessionmaker, clock, quantity=6)  # 2058
    first = await _as_caller(sessionmaker, clock, uid, cid, acknowledged_total=2058)
    assert isinstance(first, DomainError) and first.code == "budget_ack_required"
    # The mismatch is rolled back by the caller; the challenge it follows was committed.
    second = await _as_caller(sessionmaker, clock, uid, cid, acknowledged_total=1)
    assert isinstance(second, DomainError) and second.code == "budget_ack_mismatch"
    third = await _as_caller(sessionmaker, clock, uid, cid, acknowledged_total=2058)
    assert isinstance(third, PlaceResult) and third.order.bill.total == 2058
    assert third.already_placed is False
    async with sessionmaker() as s:
        assert await count_orders(s) == 1


async def test_a_rolled_back_challenge_is_asked_again(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    """Without the caller's commit the challenge is lost, so the agent is asked again."""
    uid, cid = await _commit_cart(sessionmaker, clock, quantity=6)
    async with sessionmaker() as s:
        ctx = Ctx(session=s, user_id=uid, now=clock.now)
        with pytest.raises(DomainError):
            await place_order(ctx, confirmation_id=cid)
        await s.rollback()
    again = await _as_caller(sessionmaker, clock, uid, cid, acknowledged_total=2058)
    assert isinstance(again, DomainError) and again.code == "budget_ack_required"


# --- tracking -----------------------------------------------------------------------------


async def test_tracking_follows_the_clock(veg: Ctx, previewed: PreviewResult, clock: Clock):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order

    async def track() -> OrderResult:
        return await track_order(veg)  # default: the latest order

    expected = [
        (0, "PLACED", [True, False, False, False, False], True, 5),
        (3, "ACCEPTED", [True, True, False, False, False], True, 5),
        (6, "PREPARING", [True, True, True, False, False], True, 5),
        (29, "PREPARING", [True, True, True, False, False], True, 5),
        (30, "OUT_FOR_DELIVERY", [True, True, True, True, False], False, 5),
        (95, "OUT_FOR_DELIVERY", [True, True, True, True, False], False, 5),
        (96, "DELIVERED", [True] * 5, False, None),
        (86400, "DELIVERED", [True] * 5, False, None),
    ]
    elapsed = 0
    for at, status, reached, cancellable, poll in expected:
        clock.advance(at - elapsed)
        elapsed = at
        o = (await track()).order
        assert o.order_id == placed.order_id
        assert (o.status, [t.reached for t in o.timeline], o.cancellable) == (
            status,
            reached,
            cancellable,
        )
        assert o.poll_after_seconds == poll
        assert o.estimated_delivery_at == placed.estimated_delivery_at


async def test_track_by_id_and_latest(veg: Ctx, clock: Clock):
    await add_to_cart(veg, dish_id="D0001")
    first = await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    clock.advance(60)
    await add_to_cart(veg, dish_id="D0001", quantity=2)
    second = await place_order(veg, confirmation_id=(await preview_order(veg)).confirmation_id)
    assert (await track_order(veg)).order.order_id == second.order.order_id
    by_id = await track_order(veg, order_id=first.order.order_id)
    assert by_id.order.order_id == first.order.order_id and by_id.order.bill.total == 343
    assert by_id.order.status == "OUT_FOR_DELIVERY"  # 60 s after placing at 3 s a minute


async def test_track_with_no_orders(veg: Ctx):
    with pytest.raises(DomainError) as e:
        await track_order(veg)
    assert e.value.code == "not_found"
    with pytest.raises(DomainError) as e:
        await track_order(veg, order_id="ord_missing")
    assert e.value.code == "not_found"


async def test_order_is_a_snapshot(veg: Ctx, previewed: PreviewResult, db: AsyncSession):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    await _reprice(db, "D0001", 999)
    dish = await db.get(Dish, "D0001")
    assert dish is not None
    dish.name = "Renamed Dosa"
    await db.flush()
    o = (await track_order(veg, order_id=placed.order_id)).order
    assert o.lines == placed.lines
    assert (o.lines[0].unit_price, o.lines[0].line_total, o.bill.total) == (343, 343, 343)
    assert o.lines[0].name != "Renamed Dosa"


# --- cancelling ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "status_before"),
    [(0, "PLACED"), (3, "ACCEPTED"), (6, "PREPARING"), (29, "PREPARING")],
)
async def test_cancel_window(
    veg: Ctx,
    previewed: PreviewResult,
    clock: Clock,
    db: AsyncSession,
    seconds: int,
    status_before: str,
):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    clock.advance(seconds)
    assert (await track_order(veg)).order.status == status_before
    r = await cancel_order(veg, order_id=placed.order_id)
    o = r.order
    assert (o.order_id, o.status, o.cancellable, o.poll_after_seconds) == (
        placed.order_id,
        "CANCELLED",
        False,
        None,
    )
    assert r.messages == []
    reached = [t.reached for t in o.timeline]
    assert (await _order_row(db, placed.order_id)).cancelled_at == clock.now()

    clock.advance(3600)
    later = (await track_order(veg)).order
    assert later.status == "CANCELLED" and [t.reached for t in later.timeline] == reached

    again = await cancel_order(veg, order_id=placed.order_id)
    assert again.order == later
    assert [(m.code, m.severity) for m in again.messages] == [("already_cancelled", "info")]
    assert (await _order_row(db, placed.order_id)).cancelled_at == clock.now() - timedelta(
        seconds=3600
    )


async def test_cannot_cancel_after_pickup(veg: Ctx, previewed: PreviewResult, clock: Clock):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    clock.advance(30)
    with pytest.raises(DomainError) as e:
        await cancel_order(veg, order_id=placed.order_id)
    assert e.value.code == "cancel_not_allowed"
    assert e.value.details == {"order_id": placed.order_id, "status": "OUT_FOR_DELIVERY"}
    clock.advance(66)
    with pytest.raises(DomainError) as e:
        await cancel_order(veg, order_id=placed.order_id)
    assert e.value.code == "cancel_not_allowed"
    assert e.value.details == {"order_id": placed.order_id, "status": "DELIVERED"}
    assert (await track_order(veg)).order.status == "DELIVERED"


async def test_cancel_unknown_order(veg: Ctx):
    with pytest.raises(DomainError) as e:
        await cancel_order(veg, order_id="ord_missing")
    assert e.value.code == "not_found"


async def test_cancelled_order_does_not_revive_the_quote(
    veg: Ctx, previewed: PreviewResult, db: AsyncSession
):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    await cancel_order(veg, order_id=placed.order_id)
    r = await place_order(veg, confirmation_id=previewed.confirmation_id)
    assert r.already_placed and r.order.status == "CANCELLED"
    assert await count_orders(db) == 1


# --- privacy ------------------------------------------------------------------------------


async def test_orders_are_private(
    veg: Ctx, previewed: PreviewResult, make_user: MakeUser, db: AsyncSession
):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    other = await make_user(diet="veg")
    calls: list[Callable[[], Awaitable[OrderResult]]] = [
        lambda: track_order(other, order_id=placed.order_id),
        lambda: track_order(other),
        lambda: cancel_order(other, order_id=placed.order_id),
    ]
    for call in calls:
        with pytest.raises(DomainError) as e:
            await call()
        assert e.value.code == "not_found"
        assert e.value.details in (None, {"order_id": placed.order_id})
    assert (await list_orders(other)).orders == []
    assert (await _order_row(db, placed.order_id)).cancelled_at is None
    assert (await track_order(veg)).order.status == "PLACED"


# --- listing ------------------------------------------------------------------------------


async def test_list_orders(veg: Ctx, clock: Clock):
    assert (await list_orders(veg)).orders == []
    ids = []
    for qty in (1, 2, 3):
        await add_to_cart(veg, dish_id="D0001", quantity=qty)
        p = await preview_order(veg)
        ids.append((await place_order(veg, confirmation_id=p.confirmation_id)).order.order_id)
        clock.advance(60)
    result = await list_orders(veg)
    assert [o.order_id for o in result.orders] == ids[::-1]
    newest = result.orders[0]  # placed 60 s ago: out for delivery at 30 s
    assert (newest.status, newest.total, newest.restaurant.id) == (
        "OUT_FOR_DELIVERY",
        1029,
        "R001",
    )
    assert newest.placed_at == "2026-12-21T10:02:00+00:00"
    assert [line.quantity for line in newest.lines] == [3]
    assert result.orders[2].status == "DELIVERED"
    assert [o.order_id for o in (await list_orders(veg, limit=2)).orders] == ids[:0:-1]
    assert len((await list_orders(veg, limit=1)).orders) == 1
    assert len((await list_orders(veg, limit=20)).orders) == 3
    assert result.messages == []


async def test_list_shows_cancelled(veg: Ctx, previewed: PreviewResult):
    placed = (await place_order(veg, confirmation_id=previewed.confirmation_id)).order
    await cancel_order(veg, order_id=placed.order_id)
    assert [o.status for o in (await list_orders(veg)).orders] == ["CANCELLED"]


@pytest.mark.parametrize("limit", [0, 21, -1, True, "5", 5.0, None])
async def test_list_limit_bounds(veg: Ctx, limit: object):
    with pytest.raises(DomainError) as e:
        await list_orders(veg, limit=limit)  # type: ignore[arg-type]
    assert e.value.code == "invalid_input"
    assert e.value.details is not None and e.value.details["field"] == "limit"
