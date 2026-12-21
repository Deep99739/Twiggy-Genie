"""get_pending_quote: the caller's live confirmation, read without locks or writes."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeUser
from tests.support import Clock
from twiggy.core.cart import add_to_cart, clear_cart, update_cart_item
from twiggy.core.constants import CONFIRMATION_TTL_SECONDS
from twiggy.core.errors import DomainError
from twiggy.core.orders import place_order
from twiggy.core.quotes import (
    PendingQuote,
    QuoteOutcome,
    get_pending_quote,
    get_quote_outcome,
    preview_order,
)
from twiggy.core.types import Ctx


async def test_pending_quote(veg: Ctx, clock: Clock):
    assert await get_pending_quote(veg) is None
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    q = await get_pending_quote(veg)
    assert q is not None
    assert (q.confirmation_id, q.total, q.ack_challenged) == (p.confirmation_id, 343, False)
    await update_cart_item(veg, dish_id="D0001", quantity=2)
    assert await get_pending_quote(veg) is None  # the cart moved on
    await preview_order(veg)
    clock.advance(601)
    assert await get_pending_quote(veg) is None  # expired


async def test_pending_quote_fields_match_the_preview(veg: Ctx, clock: Clock):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    q = await get_pending_quote(veg)
    assert q == PendingQuote(
        confirmation_id=p.confirmation_id,
        total=343,
        requires_ack=False,
        ack_challenged=False,
        ack_reasons=[],
        expires_at=datetime.fromisoformat(p.expires_at),
    )
    assert q is not None
    assert q.expires_at.utcoffset() == UTC.utcoffset(None)
    assert (q.expires_at - clock.now()).total_seconds() == CONFIRMATION_TTL_SECONDS


async def test_expiry_is_exclusive_at_the_instant(veg: Ctx, clock: Clock):
    """Like place_order: at `expires_at` exactly, the quote is already expired."""
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    clock.advance(CONFIRMATION_TTL_SECONDS - 1)
    assert await get_pending_quote(veg) is not None
    clock.advance(1)
    assert await get_pending_quote(veg) is None


async def test_newest_preview_wins(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    second = await preview_order(veg)
    q = await get_pending_quote(veg)
    assert q is not None and q.confirmation_id == second.confirmation_id


async def test_acknowledgement_state_is_reported(
    big_cart: tuple[Ctx, str, int],
):
    ctx, confirmation_id, total = big_cart
    q = await get_pending_quote(ctx)
    assert q is not None
    assert (q.confirmation_id, q.total) == (confirmation_id, total)
    assert (q.requires_ack, q.ack_reasons, q.ack_challenged) == (True, ["above_2000"], False)

    with pytest.raises(DomainError) as e:
        await place_order(ctx, confirmation_id=confirmation_id)
    assert e.value.code == "budget_ack_required"
    q = await get_pending_quote(ctx)
    assert q is not None and q.ack_challenged is True


async def test_placed_quote_is_not_pending(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    await place_order(veg, confirmation_id=p.confirmation_id)
    assert await get_pending_quote(veg) is None


async def test_cleared_cart_has_no_pending_quote(veg: Ctx):
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    await clear_cart(veg)
    assert await get_pending_quote(veg) is None


async def test_another_users_quote_is_invisible(veg: Ctx, make_user: MakeUser):
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    other = await make_user(diet="veg")
    assert await get_pending_quote(other) is None


async def test_reading_writes_nothing(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    await preview_order(veg)
    await db.flush()
    assert await get_pending_quote(veg) is not None
    assert not db.new and not db.dirty and not db.deleted


# --- get_quote_outcome: what became of a confirmation the chat showed -----------------------


async def test_quote_outcome_follows_the_quote(veg: Ctx, clock: Clock):
    await add_to_cart(veg, dish_id="D0001")
    first = await preview_order(veg)
    outcome = await get_quote_outcome(veg, first.confirmation_id)
    assert outcome == QuoteOutcome(status="active", order_id=None)

    second = await preview_order(veg)  # supersedes the first
    assert await get_quote_outcome(veg, first.confirmation_id) == QuoteOutcome(
        status="superseded", order_id=None
    )

    placed = await place_order(veg, confirmation_id=second.confirmation_id)
    assert await get_quote_outcome(veg, second.confirmation_id) == QuoteOutcome(
        status="consumed", order_id=placed.order.order_id
    )


async def test_quote_outcome_is_none_for_unknown_or_foreign_ids(veg: Ctx, make_user: MakeUser):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    other = await make_user(diet="veg")
    assert await get_quote_outcome(other, p.confirmation_id) is None
    assert await get_quote_outcome(veg, "cnf_" + "0" * 32) is None
    assert await get_quote_outcome(veg, "") is None


async def test_quote_outcome_writes_nothing(veg: Ctx, db: AsyncSession):
    await add_to_cart(veg, dish_id="D0001")
    p = await preview_order(veg)
    await place_order(veg, confirmation_id=p.confirmation_id)
    await db.flush()
    assert await get_quote_outcome(veg, p.confirmation_id) is not None
    assert not db.new and not db.dirty and not db.deleted
