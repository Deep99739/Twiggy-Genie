"""Deleting rows that nobody can use any more.

Rate-limit counters, expired logins and previews that were never ordered would otherwise be
kept for ever. What a user can still see stays: orders and the quotes behind them, chats, and
the audit log, which the safety page counts from. OAuth requests and codes are deleted where
they are used (twiggy.core.oauth). The caller commits.
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import CursorResult, delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.db.models import Order, Quote, RateLimit, Session

RATE_LIMITS_KEPT = timedelta(days=1)  # the windows last a minute
QUOTES_KEPT = timedelta(days=30)  # after they expire, so an old one is still called expired
CLEANUP_LOCK = 7_894_411_207  # an arbitrary number, one above the migrations' lock


async def clean_up(session: AsyncSession, now: datetime) -> dict[str, int]:
    """Delete them and return how many went, by table. {} if another server is at it."""
    if not await session.scalar(select(func.pg_try_advisory_xact_lock(CLEANUP_LOCK))):
        return {}
    ordered = exists().where(Order.quote_id == Quote.id)
    unusable = {
        "rate_limits": delete(RateLimit).where(RateLimit.window_start < now - RATE_LIMITS_KEPT),
        "sessions": delete(Session).where(Session.expires_at <= now),
        "quotes": delete(Quote).where(Quote.expires_at < now - QUOTES_KEPT, ~ordered),
    }
    deleted: dict[str, int] = {}
    for table, statement in unusable.items():
        result: CursorResult[Any] = await session.execute(  # type: ignore[assignment]
            statement.execution_options(synchronize_session=False)
        )
        deleted[table] = result.rowcount
    return deleted
