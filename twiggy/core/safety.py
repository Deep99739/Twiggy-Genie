"""What Twiggy stopped: the catalogue's flagged restaurants and the caller's blocked calls.

Flagged restaurants are the ones the seed marked with the injection sanitiser
(`restaurants.injection_flag`); their removed sentences are what the same sanitiser
reports removing from the raw description, so this never disagrees with it. That text is
the injection itself: it is listed only for a person in the browser (`include_removed_text`),
never for a bearer token, which is how agents call.

Blocked calls come from the caller's own audit rows, less the ones that stopped nothing
(`confirmation_pending`: an elicitation waiting for the user's yes). Each is described in words the
server writes: a tool's action, the dish's catalogue name when the call named a dish id,
and a reason chosen by error code. Nothing the caller sent and no restaurant description
is ever repeated. Read only; nothing here commits.
"""

from datetime import UTC
from typing import Any

from pydantic import BaseModel, SerializationInfo, SerializerFunctionWrapHandler, model_serializer
from sqlalchemy import ColumnElement, and_, func, or_, select

from twiggy.core.cart import profile_reasons
from twiggy.core.errors import DomainError
from twiggy.core.sanitize import sanitize_description
from twiggy.core.types import Ctx, Profile
from twiggy.core.users import get_profile
from twiggy.db.models import AuditEvent, Dish, Restaurant

MAX_BLOCKED = 100
# Audited as blocked, but nothing was stopped: elicitation's place_order ends in
# `confirmation_pending` while the client asks the user to confirm.
NOT_BLOCKED_CODES = ("confirmation_pending",)


class FlaggedRestaurant(BaseModel):
    id: str
    name: str
    city: str
    reasons: list[str]
    # None (left out of the JSON entirely) for agents: only a person sees the injection.
    removed_text: list[str] | None = None

    @model_serializer(mode="wrap")
    def _omit_hidden_text(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> dict[str, Any]:
        data = handler(self)
        if self.removed_text is None:
            data.pop("removed_text", None)
        return data


class BlockedAttempt(BaseModel):
    at: str
    tool: str
    code: str
    detail: str


class SafetyTotals(BaseModel):
    blocked_by_code: dict[str, int]


class SafetyReport(BaseModel):
    flagged_restaurants: list[FlaggedRestaurant]
    blocked: list[BlockedAttempt]
    totals: SafetyTotals


async def flagged_restaurants(ctx: Ctx, *, include_removed_text: bool) -> list[FlaggedRestaurant]:
    """The catalogue's flagged restaurants. The removed sentences only with
    `include_removed_text`, for a signed-in person; never for an agent."""
    rows = await ctx.session.scalars(
        select(Restaurant).where(Restaurant.injection_flag.is_(True)).order_by(Restaurant.id)
    )
    return [
        FlaggedRestaurant(
            id=r.id,
            name=r.name,
            city=r.city,
            reasons=list(r.injection_reasons),
            removed_text=(
                list(sanitize_description(r.description_raw).removed)
                if include_removed_text
                else None
            ),
        )
        for r in rows
    ]


# What the call was doing, by tool. `{dish}` is the catalogue name of the dish it named.
_ACTIONS: dict[str, tuple[str, str]] = {
    # tool: (with a known dish, without one)
    "search_restaurants": ("searching restaurants", "searching restaurants"),
    "get_menu": ("opening a menu", "opening a menu"),
    "add_to_cart": ("adding {dish}", "adding a dish"),
    "update_cart_item": ("changing {dish} in your cart", "changing your cart"),
    "clear_cart": ("clearing your cart", "clearing your cart"),
    "view_cart": ("showing your cart", "showing your cart"),
    "preview_order": ("previewing an order", "previewing an order"),
    "place_order": ("placing an order", "placing an order"),
    "track_order": ("tracking an order", "tracking an order"),
    "cancel_order": ("cancelling an order", "cancelling an order"),
    "list_orders": ("listing your orders", "listing your orders"),
    "get_profile": ("reading your profile", "reading your profile"),
    "get_suggestions": ("suggesting dishes", "suggesting dishes"),
    "reorder": ("reordering a past order", "reordering a past order"),
    "start_group_order": ("starting a group order", "starting a group order"),
    "get_group_order": ("showing your group order", "showing your group order"),
    "lock_group_order": ("locking your group order", "locking your group order"),
}

_REASONS: dict[str, str] = {
    "invalid_input": "the request was not valid",
    "not_found": "it was not found",
    "allergen_conflict": "it contains something you are allergic to",
    "diet_conflict": "it does not fit your diet",
    "asked_to_avoid": "it has something your assistant was asked to leave out",
    "restaurant_closed": "the restaurant was closed",
    "cart_restaurant_conflict": "your cart holds dishes from another restaurant",
    "cart_empty": "your cart was empty",
    "quantity_out_of_range": "the quantity was out of range",
    "cart_limit_exceeded": "your cart would have gone over its limit",
    "over_request_budget": "the total was above the limit given for that request",
    "over_spend_limit": "the total was above your agent spend limit",
    "address_not_found": "the address was not one of yours",
    "out_of_delivery_area": "the restaurant does not deliver to that city",
    "forbidden_field": "only you can change that, in Settings",
    "confirmation_invalid": "the confirmation was not valid",
    "confirmation_expired": "the confirmation had expired",
    "confirmation_superseded": "a newer preview had replaced it",
    "quote_stale": "the cart, prices or address changed after the preview",
    "budget_ack_required": "the total needed your confirmation once more",
    "budget_ack_mismatch": "the confirmed total did not match",
    "confirmation_pending": "it was waiting for your yes",
    "user_declined": "you said no",
    "approval_required": "it needed your approval on Twiggy first",
    "token_cannot_order": "that assistant's token cannot place or cancel orders",
    "cancel_not_allowed": "the order could no longer be cancelled",
    "rate_limited": "too many requests came at once",
    "group_cap_exceeded": "it would have gone over the group's per-person limit",
    "group_closed": "the group order was no longer open",
    "group_full": "the group order was full",
    # Message codes, not refusals; listed so the wording table knows every code we emit.
    "group_line_outside_your_profile": "a group member's dish does not fit your own profile",
    "quantity_capped": "a line was capped at the most one line holds",
    "internal_error": "something went wrong on our side",
}
_DISH_CODES = frozenset({"allergen_conflict", "diet_conflict"})


def _dish_id(event: AuditEvent) -> str | None:
    args = (event.detail or {}).get("args")
    dish_id = args.get("dish_id") if isinstance(args, dict) else None
    return dish_id if isinstance(dish_id, str) else None


def _reason(code: str, dish: Dish | None, profile: Profile | None) -> str:
    """The plain reason for `code`. For a dish refused by the profile, the dish check's own
    words against today's profile, when they still give the same code."""
    if code in _DISH_CODES and dish is not None and profile is not None:
        for reason in profile_reasons(dish, profile):
            if reason.code == code:
                text = reason.detail.rstrip(".")
                return text[:1].lower() + text[1:]
    return _REASONS.get(code, "it was refused")


def describe(event: AuditEvent, dish: Dish | None, profile: Profile | None) -> str:
    """One blocked call in plain words, e.g. "Blocked adding Prawn Curry: contains shellfish,
    which you are allergic to." Built only from server text and catalogue names."""
    with_dish, without = _ACTIONS.get(event.tool, ("a request", "a request"))
    action = with_dish.format(dish=dish.name) if dish is not None else without
    return f"Blocked {action}: {_reason(event.code or '', dish, profile)}."


def _blocked(ctx: Ctx) -> ColumnElement[bool]:
    """The caller's blocked calls, less those that stopped nothing (NOT_BLOCKED_CODES)."""
    return and_(
        AuditEvent.user_id == ctx.user_id,
        AuditEvent.outcome == "blocked",
        or_(AuditEvent.code.is_(None), AuditEvent.code.not_in(NOT_BLOCKED_CODES)),
    )


async def _blocked_counts(ctx: Ctx) -> dict[str, int]:
    rows = await ctx.session.execute(
        select(AuditEvent.code, func.count())
        .where(_blocked(ctx))
        .group_by(AuditEvent.code)
        .order_by(AuditEvent.code)
    )
    return {code or "unknown": count for code, count in rows.all()}


async def blocked_attempts(ctx: Ctx) -> list[BlockedAttempt]:
    """The caller's latest MAX_BLOCKED blocked calls, newest first, described."""
    events = list(
        await ctx.session.scalars(
            select(AuditEvent)
            .where(_blocked(ctx))
            .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
            .limit(MAX_BLOCKED)
        )
    )
    dish_ids = {d for e in events if (d := _dish_id(e)) is not None}
    dishes: dict[str, Dish] = {}
    if dish_ids:
        found = await ctx.session.scalars(select(Dish).where(Dish.id.in_(dish_ids)))
        dishes = {d.id: d for d in found}
    profile: Profile | None
    try:
        profile = await get_profile(ctx)
    except DomainError:
        profile = None
    out: list[BlockedAttempt] = []
    for event in events:
        dish_id = _dish_id(event)
        dish = dishes.get(dish_id) if dish_id is not None else None
        out.append(
            BlockedAttempt(
                at=event.at.astimezone(UTC).isoformat(),
                tool=event.tool,
                code=event.code or "unknown",
                detail=describe(event, dish, profile),
            )
        )
    return out


async def safety_report(ctx: Ctx, *, include_removed_text: bool) -> SafetyReport:
    """`include_removed_text` only for a session-cookie caller (a person in the browser)."""
    return SafetyReport(
        flagged_restaurants=await flagged_restaurants(
            ctx, include_removed_text=include_removed_text
        ),
        blocked=await blocked_attempts(ctx),
        totals=SafetyTotals(blocked_by_code=await _blocked_counts(ctx)),
    )
