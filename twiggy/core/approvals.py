"""Approving an assistant's order on the Twiggy website (the page at /approve/<id>).

A user who turned `approve_on_site` on is asked here, not only by their assistant. The page
shows one quote, and Approve stamps `quotes.approved_at`. It orders nothing: `place_order`
then lets the assistant through, for that quote and no other. A changed cart, a new preview
or an expired quote fails the same checks `place_order` runs, so it can be neither shown for
approval nor placed.

Only a signed-in browser session reaches this (see `twiggy.api.v1`): no tool, token or Genie
path does. Nothing here commits.
"""

from datetime import UTC
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select

from twiggy.core.cart import LoadedCart, bill_for, load_active_cart
from twiggy.core.errors import DomainError
from twiggy.core.orders import check_placeable, lock_quote
from twiggy.core.quotes import OrderPreview, buyer_messages, order_preview_view
from twiggy.core.types import Ctx, Message
from twiggy.db.models import Order, Quote


class Approval(BaseModel):
    """One quote, as its approval page shows it."""

    confirmation_id: str
    state: Literal["waiting", "approved", "ordered"]
    expires_at: str
    order_preview: OrderPreview | None = None  # None once ordered: the order's page has it
    order_id: str | None = None


class ApprovalResult(BaseModel):
    approval: Approval
    messages: list[Message]  # the preview's own warnings: this is where the user decides


def _unknown() -> DomainError:
    # The same answer for a made-up id and another user's: never reveal which.
    return DomainError("not_found", "There is no such order to approve.")


async def _approval(ctx: Ctx, quote: Quote | None, loaded: LoadedCart | None) -> ApprovalResult:
    """The quote as the page shows it now, or the reason it can no longer be approved."""
    if quote is None:
        raise _unknown()
    expires_at = quote.expires_at.astimezone(UTC).isoformat()
    if quote.status == "consumed":
        order_id = await ctx.session.scalar(
            select(Order.id).where(Order.quote_id == quote.id, Order.user_id == ctx.user_id)
        )
        ordered = Approval(
            confirmation_id=quote.id, state="ordered", expires_at=expires_at, order_id=order_id
        )
        return ApprovalResult(approval=ordered, messages=[])
    checked = await check_placeable(ctx, quote, loaded, ctx.now())
    cart, restaurant, address = checked.loaded, checked.restaurant, checked.address
    approval = Approval(
        confirmation_id=quote.id,
        state="waiting" if quote.approved_at is None else "approved",
        expires_at=expires_at,
        order_preview=order_preview_view(cart, restaurant, address, bill_for(cart.lines)),
    )
    return ApprovalResult(
        approval=approval, messages=buyer_messages(cart, restaurant, address, checked.profile)
    )


async def get_approval(ctx: Ctx, confirmation_id: str) -> ApprovalResult:
    """What the page shows for one of the caller's quotes. Read only: no locks, no writes."""
    quote = await ctx.session.scalar(
        select(Quote).where(Quote.id == confirmation_id, Quote.user_id == ctx.user_id)
    )
    return await _approval(ctx, quote, await load_active_cart(ctx))


async def approve_quote(ctx: Ctx, confirmation_id: str) -> ApprovalResult:
    """Approve one of the caller's quotes, if it could be placed now. Approving it again
    changes nothing, and one already ordered is answered as such."""
    # Cart first, then quote: the lock order preview_order and place_order use.
    loaded = await load_active_cart(ctx, for_update=True)
    quote = await lock_quote(ctx, confirmation_id)
    result = await _approval(ctx, quote, loaded)
    if quote is not None and result.approval.state == "waiting":
        quote.approved_at = ctx.now()
        await ctx.session.flush()
        result.approval.state = "approved"
    return result
