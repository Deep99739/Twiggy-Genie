"""Order previews and the confirmation ids that `place_order` requires.

`preview_order` prices the caller's cart for one of their addresses and stores a quote
bound to it: the cart version it saw and a SHA-256 hash of everything that was priced
(user, restaurant, lines with unit prices, the delivery address's contents, delivery fee,
total). A second hash of the address alone lets `place_order` say which part moved. The
quote's id is the confirmation id. `place_order` later recomputes the hash with
`build_quote_input` and refuses if anything moved. Only one quote per user is active at a
time: a new preview supersedes the earlier ones. Nothing here commits.
"""

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select, update

from twiggy.config import get_settings
from twiggy.core.asked import (
    above_search_limit,
    asked_to_avoid,
    avoided_in_cart_error,
    later_than_asked,
    limit_raised,
    what_was_asked,
)
from twiggy.core.cart import (
    LoadedCart,
    bill_for,
    eta_for,
    guest_label,
    guest_untracked_messages,
    line_label,
    line_reasons,
    line_views,
    load_active_cart,
    outside_owner_profile_messages,
    restaurant_distance,
    total_error,
    whose,
)
from twiggy.core.catalog import check_delivers_to, restaurant_messages, untracked_message
from twiggy.core.constants import (
    CONFIRMATION_TTL_SECONDS,
    MAX_CART_TOTAL_INR,
    REASK_THRESHOLD_INR,
)
from twiggy.core.errors import DomainError
from twiggy.core.types import (
    AddressView,
    Bill,
    CartLineView,
    Ctx,
    LatLng,
    Message,
    Profile,
    RestaurantRef,
)
from twiggy.core.users import get_profile, hold_addresses, resolve_address
from twiggy.db.models import Address, Cart, Order, Quote, Restaurant

AckReason = Literal["above_2000", "above_profile_budget"]

PLAIN_NEXT_STEP = (
    "Nothing is ordered yet. Show the user this preview (restaurant, dishes, total, address, "
    "delivery time), ask them to confirm it, and end your turn. Call place_order with this "
    "confirmation_id only after they reply yes to this preview: a go-ahead they gave before "
    "seeing it does not count."
)


class QuoteLine(BaseModel):
    model_config = ConfigDict(frozen=True)

    dish_id: str
    quantity: int
    unit_price: int


COORDINATE_DECIMALS = 6  # about 0.1 m; rounding keeps the hash stable across float noise


class QuoteAddress(BaseModel):
    """The delivery address as previewed: what the user was shown, and where it goes."""

    model_config = ConfigDict(frozen=True)

    address_id: str
    label: str
    line: str
    city: str
    lat: float
    lng: float

    @field_validator("lat", "lng")
    @classmethod
    def _rounded(cls, value: float) -> float:
        return round(value, COORDINATE_DECIMALS)

    @classmethod
    def of(cls, address: Address) -> "QuoteAddress":
        return cls(
            address_id=address.id,
            label=address.label,
            line=address.line,
            city=address.city,
            lat=address.lat,
            lng=address.lng,
        )


class QuoteInput(BaseModel):
    """Everything a quote's hash covers."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    restaurant_id: str
    lines: list[QuoteLine]
    address: QuoteAddress
    delivery_fee: int
    total: int


class OrderPreview(BaseModel):
    restaurant: RestaurantRef
    lines: list[CartLineView]
    bill: Bill
    deliver_to: AddressView
    eta_minutes: int


class PreviewResult(BaseModel):
    confirmation_id: str
    expires_at: str
    expires_in_seconds: int
    order_preview: OrderPreview
    requires_acknowledgment: bool
    acknowledgment_reasons: list[AckReason]
    next_step: str
    messages: list[Message]


def _sha256_json(data: object) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def compute_quote_hash(q: QuoteInput) -> str:
    """SHA-256 hex of the canonical JSON of the quote input, lines sorted by dish id.

    Coordinates are already rounded to COORDINATE_DECIMALS by `QuoteAddress`.
    """
    data = q.model_dump()
    data["lines"] = sorted(data["lines"], key=lambda line: line["dish_id"])
    return _sha256_json(data)


def compute_address_hash(address: QuoteAddress) -> str:
    """SHA-256 hex of the canonical JSON of the delivery address alone."""
    return _sha256_json(address.model_dump())


def build_quote_input(ctx: Ctx, loaded: LoadedCart, address: Address) -> QuoteInput:
    """What the caller's cart costs now, delivered to `address`, ready to hash."""
    if loaded.cart.restaurant_id is None:
        raise ValueError("a cart with no restaurant cannot be quoted")
    bill = bill_for(loaded.lines)
    return QuoteInput(
        user_id=ctx.user_id,
        restaurant_id=loaded.cart.restaurant_id,
        lines=sorted(
            (
                QuoteLine(dish_id=dish.id, quantity=line.quantity, unit_price=dish.price)
                for line, dish in loaded.lines
            ),
            key=lambda line: line.dish_id,
        ),
        address=QuoteAddress.of(address),
        delivery_fee=bill.delivery_fee,
        total=bill.total,
    )


def _check_max_total(max_total: object) -> None:
    if max_total is None:
        return
    if isinstance(max_total, bool) or not isinstance(max_total, int) or max_total < 0:
        raise DomainError(
            "invalid_input",
            "max_total must be a whole, non-negative number of rupees.",
            details={"field": "max_total"},
        )


def profile_conflict_error(loaded: LoadedCart, profile: Profile) -> DomainError | None:
    """The cart lines that no longer fit the profile each is checked against, as one error.

    That is the line's own profile for a group guest's line (set when the group was
    locked), otherwise the caller's current profile.
    """
    conflicts = [
        (line, dish, reasons)
        for line, dish in loaded.lines
        if (reasons := line_reasons(line, dish, profile))
    ]
    if not conflicts:
        return None
    described = "; ".join(
        f"{line_label(line, dish)} ({'; '.join(r.detail.rstrip('.') for r in reasons)})"
        for line, dish, reasons in conflicts
    )
    owners = {whose(line) for line, _, _ in conflicts}
    profiles = "your profile" if owners == {"your"} else "the profile they are for"
    return DomainError(
        conflicts[0][2][0].code,
        f"Your cart has dishes that no longer fit {profiles}: {described}. "
        "Remove them before ordering.",
        details={
            "conflicts": [
                {
                    "line_id": line.id,
                    "dish_id": dish.id,
                    "name": dish.name,
                    **guest_label(line),
                    "blocked_reasons": [r.model_dump() for r in reasons],
                }
                for line, dish, reasons in conflicts
            ]
        },
    )


def spend_limit_error(total: int, limit: int | None) -> DomainError | None:
    """`over_spend_limit` when `total` is above the user's agent spend limit.

    Unlike the ₹2,000 rule and the profile budget there is nothing to acknowledge: only
    the user can raise the limit, in Settings.
    """
    if limit is None or total <= limit:
        return None
    return DomainError(
        "over_spend_limit",
        f"The total is ₹{total:,}, above the ₹{limit:,} spend limit the user set for "
        "orders placed through an agent. Tell the user; only they can raise it, in Settings "
        "on the Twiggy website.",
        severity="requires_buyer_input",
        details={"total": total, "agent_spend_limit": limit},
    )


def ack_reasons_for(total: int, budget: int | None) -> list[AckReason]:
    reasons: list[AckReason] = []
    if total > REASK_THRESHOLD_INR:
        reasons.append("above_2000")
    if budget is not None and total > budget:
        reasons.append("above_profile_budget")
    return reasons


def _next_step(total: int, reasons: list[AckReason], budget: int | None) -> str:
    if not reasons:
        return PLAIN_NEXT_STEP
    limits = []
    if "above_2000" in reasons:
        limits.append(f"₹{REASK_THRESHOLD_INR:,}")
    if "above_profile_budget" in reasons:
        limits.append(f"the user's ₹{budget:,} budget")
    return (
        f"Total ₹{total:,} is above {' and '.join(limits)}. Nothing is ordered yet. Show the "
        "user this preview with this exact total, ask them to confirm it, and end your turn. "
        "An order this large takes two replies from them: after their yes, place_order orders "
        "nothing yet and gives you one more question to ask."
    )


def approval_url(confirmation_id: str) -> str:
    """The page on our website where the user approves this quote (core/approvals.py)."""
    return f"{get_settings().APP_URL.rstrip('/')}/approve/{confirmation_id}"


def _approval_step(confirmation_id: str) -> str:
    return (
        "This user approves orders on Twiggy: give them this link with the preview, "
        f"{approval_url(confirmation_id)} . A yes in the chat is not enough; place_order "
        "goes through only after they approve there."
    )


def order_preview_view(
    loaded: LoadedCart, restaurant: Restaurant, address: Address, bill: Bill
) -> OrderPreview:
    """What the user is shown before they say yes: the priced cart, going to `address`."""
    travel = restaurant_distance(LatLng(lat=address.lat, lng=address.lng), restaurant)[1]
    eta = eta_for(loaded.lines, travel)
    assert eta is not None  # the cart has lines and the travel time is known
    return OrderPreview(
        restaurant=RestaurantRef(id=restaurant.id, name=restaurant.name),
        lines=line_views(loaded.lines),
        bill=bill,
        deliver_to=AddressView(
            address_id=address.id, label=address.label, line=address.line, city=address.city
        ),
        eta_minutes=eta,
    )


def buyer_messages(
    loaded: LoadedCart, restaurant: Restaurant, address: Address, profile: Profile
) -> list[Message]:
    """What the user should know before saying yes to this cart, wherever they are asked.
    By then the order may be placed, also one an assistant drew up from another city."""
    km, travel = restaurant_distance(LatLng(lat=address.lat, lng=address.lng), restaurant)
    return [
        *restaurant_messages(restaurant, km, travel, other_cities=True),
        *untracked_message(profile),
        *guest_untracked_messages(loaded.lines),
        *outside_owner_profile_messages(loaded.lines, profile),
    ]


async def preview_order(
    ctx: Ctx, *, address_id: str | None = None, max_total: int | None = None
) -> PreviewResult:
    """Price the caller's cart for an address and issue a ten-minute confirmation id.

    Refuses, in this order: an empty cart, a closed restaurant, any line that no longer
    fits the current profile, a dish an outside assistant was asked to leave out
    (`core/asked.py`), an address that is not the caller's or is in another city than the
    restaurant (`check_delivers_to`), a total above the cart cap, above the user's agent spend limit
    (`over_spend_limit`, no acknowledgment path) or above `max_total`. An assistant that
    leaves `max_total` out is held to the last one it gave for this order. A refused preview
    changes nothing; a successful one supersedes the caller's earlier active quotes.
    """
    _check_max_total(max_total)
    now = ctx.now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("ctx.now() must return a timezone-aware datetime")
    # Locked so the version stored with the quote is the one that was priced.
    loaded = await load_active_cart(ctx, for_update=True)
    # Cart first, then the caller's addresses: a city change in flight finishes before
    # the address is read, and none can start until this preview commits (and so is
    # visible to the change, which supersedes it).
    await hold_addresses(ctx)
    if loaded is None or not loaded.lines:
        raise DomainError("cart_empty", "Your cart is empty. Add dishes before previewing.")
    restaurant = loaded.restaurant
    if restaurant is None:  # the foreign key forbids this; refuse rather than trust it
        raise DomainError("cart_empty", "Your cart has no restaurant. Add dishes again.")
    if not restaurant.is_open:
        raise DomainError(
            "restaurant_closed",
            f"{restaurant.name} is closed now and cannot take orders.",
            details={"restaurant_id": restaurant.id},
        )
    profile = await get_profile(ctx)
    if (conflict := profile_conflict_error(loaded, profile)) is not None:
        raise conflict
    asked = await what_was_asked(ctx)
    own_dishes = [dish for line, dish in loaded.lines if line.added_for is None]
    if (avoided := avoided_in_cart_error(asked, own_dishes)) is not None:
        raise avoided
    address = await resolve_address(ctx, address_id)
    check_delivers_to(ctx, restaurant, address)

    quote_input = build_quote_input(ctx, loaded, address)
    bill = Bill(
        subtotal=quote_input.total - quote_input.delivery_fee,
        delivery_fee=quote_input.delivery_fee,
        total=quote_input.total,
    )  # the bill that was hashed, not a second pricing of the cart
    total = quote_input.total
    # Only reachable when a dish was repriced after it was added: the cart refuses it.
    if total > MAX_CART_TOTAL_INR:
        raise total_error(total)
    if (limit_error := spend_limit_error(total, profile.agent_spend_limit)) is not None:
        raise limit_error
    limit = max_total if max_total is not None else asked.max_total
    if limit is not None and total > limit:
        given = "limit for this request" if max_total is not None else "limit given for this order"
        raise DomainError(
            "over_request_budget",
            f"The total is ₹{total:,}, above the ₹{limit:,} {given}. Leaving max_total out does "
            "not lift it: change the cart, or, once the user agrees to spend more, send the "
            "amount they agreed to as max_total.",
            details={"total": total, "max_total": limit},
        )

    # Supersede before inserting: the database allows one active quote per user.
    await ctx.session.execute(
        update(Quote)
        .where(Quote.user_id == ctx.user_id, Quote.status == "active")
        .values(status="superseded")
    )
    reasons = ack_reasons_for(total, profile.budget)
    expires_at = now.astimezone(UTC) + timedelta(seconds=CONFIRMATION_TTL_SECONDS)
    quote = Quote(
        id=f"cnf_{secrets.token_hex(16)}",
        user_id=ctx.user_id,
        cart_id=loaded.cart.id,
        cart_version=loaded.cart.version,
        quote_hash=compute_quote_hash(quote_input),
        address_hash=compute_address_hash(quote_input.address),
        address_id=address.id,
        total=total,
        requires_ack=bool(reasons),
        ack_reasons=list(reasons),
        ack_challenged_at=None,
        status="active",
        expires_at=expires_at,
        order_id=None,
    )
    ctx.session.add(quote)
    await ctx.session.flush()

    next_step = _next_step(total, reasons, profile.budget)
    if ctx.via == "agent" and profile.approve_on_site:
        next_step = f"{next_step} {_approval_step(quote.id)}"
    not_as_asked = [*limit_raised(asked, max_total), *asked_to_avoid(asked, own_dishes)]
    if limit is None:  # one that was given for the order was checked above
        not_as_asked += above_search_limit(asked, total)
    order_preview = order_preview_view(loaded, restaurant, address, bill)
    not_as_asked += later_than_asked(asked, order_preview.eta_minutes)
    return PreviewResult(
        confirmation_id=quote.id,
        expires_at=expires_at.isoformat(),
        expires_in_seconds=CONFIRMATION_TTL_SECONDS,
        order_preview=order_preview,
        requires_acknowledgment=bool(reasons),
        acknowledgment_reasons=reasons,
        next_step=" ".join([*(m.content for m in not_as_asked), next_step]),
        messages=[*not_as_asked, *buyer_messages(loaded, restaurant, address, profile)],
    )


class PendingQuote(BaseModel):
    """The caller's live confirmation: what Genie may ask the user to say yes to."""

    confirmation_id: str
    total: int
    requires_ack: bool
    ack_challenged: bool
    ack_reasons: list[AckReason]
    expires_at: datetime


async def get_pending_quote(ctx: Ctx) -> PendingQuote | None:
    """The caller's active, unexpired quote for their cart as it is now, or None.

    "As it is now" means the quote was issued for the caller's active cart at its current
    version: any cart change since the preview makes it stale, and so not pending. Read
    only: no locks and no writes, so `place_order`'s own checks still decide.
    """
    now = ctx.now()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("ctx.now() must return a timezone-aware datetime")
    quote = await ctx.session.scalar(
        select(Quote)
        .join(Cart, Cart.id == Quote.cart_id)
        .where(
            Quote.user_id == ctx.user_id,
            Quote.status == "active",
            Quote.expires_at > now,
            Cart.user_id == ctx.user_id,
            Cart.status == "active",
            Cart.version == Quote.cart_version,
        )
    )
    if quote is None:
        return None
    return PendingQuote(
        confirmation_id=quote.id,
        total=quote.total,
        requires_ack=quote.requires_ack,
        ack_challenged=quote.ack_challenged_at is not None,
        # Validated against AckReason by the model; the column only ever holds those.
        ack_reasons=cast(list[AckReason], list(quote.ack_reasons)),
        expires_at=quote.expires_at.astimezone(UTC),
    )


class QuoteOutcome(BaseModel):
    """What became of one of the caller's quotes: its status, and the order it placed."""

    status: Literal["active", "superseded", "consumed"]
    order_id: str | None


async def get_quote_outcome(ctx: Ctx, confirmation_id: str) -> QuoteOutcome | None:
    """The status of the caller's quote `confirmation_id` and the order it placed, if any.

    None for an id that is not one of the caller's quotes (made up, or another user's).
    Read only: no locks and no writes. The order comes from the orders table, which is
    the source of truth for the link.
    """
    if not confirmation_id:
        return None
    row = (
        await ctx.session.execute(
            select(Quote.status, Order.id)
            .outerjoin(Order, (Order.quote_id == Quote.id) & (Order.user_id == ctx.user_id))
            .where(Quote.id == confirmation_id, Quote.user_id == ctx.user_id)
        )
    ).first()
    if row is None:
        return None
    status, order_id = row
    # Validated against the Literal; the CHECK constraint keeps the column to those values.
    return QuoteOutcome.model_validate({"status": status, "order_id": order_id})
