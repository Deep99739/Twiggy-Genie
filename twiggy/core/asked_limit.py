"""The price limit a user's assistant last searched with, for a check when an order is previewed.

"Order me something under 300" often reaches the server as a search with a limit, then a cart
and a preview that no longer mention it. Two dishes at ₹200 each pass that search and break
the user's budget. The searches are already in the audit log, so the preview can compare its
total with the limit they used and say so.

It is a warning, not a refusal: the limit may have been meant per dish. A limit the caller
sends as `max_total` is enforced by `preview_order` itself.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import select

from twiggy.core.query_limits import read_limits
from twiggy.core.types import Ctx
from twiggy.db.models import AuditEvent

LOOK_BACK = timedelta(minutes=30)
_MAX_EVENTS = 30
_SEARCHES = ("search_restaurants", "get_menu")


def _limit_in(args: dict[str, Any]) -> int | None:
    stated = args.get("max_price")
    query = args.get("query")
    limits = [
        stated if isinstance(stated, int) else None,
        read_limits(query).max_price if isinstance(query, str) else None,
    ]
    return min((n for n in limits if n is not None), default=None)


async def asked_limit(ctx: Ctx) -> int | None:
    """The limit of the caller's latest search that had one, since their last order."""
    rows = await ctx.session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.user_id == ctx.user_id,
            AuditEvent.tool.in_((*_SEARCHES, "place_order")),
            AuditEvent.outcome == "ok",
            AuditEvent.at > ctx.now() - LOOK_BACK,
        )
        .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
        .limit(_MAX_EVENTS)
    )
    for event in rows:
        if event.tool == "place_order":
            return None
        limit = _limit_in(dict((event.detail or {}).get("args") or {}))
        if limit is not None:
            return limit
    return None
