"""Fixed one-minute-window rate limiting, counted in the `rate_limits` table."""

import math
from datetime import datetime, timedelta

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.db.models import RateLimit

WINDOW = timedelta(minutes=1)


def window_start(now: datetime) -> datetime:
    return now.replace(second=0, microsecond=0)


async def hit_rate_limit(session: AsyncSession, key: str, limit: int, now: datetime) -> bool:
    """Count one hit for `key` in the current minute; True when the count exceeds `limit`.

    The increment is a single atomic upsert, so concurrent requests cannot both slip
    under the limit. The caller commits.
    """
    stmt = insert(RateLimit).values(key=key, window_start=window_start(now), count=1)
    stmt = stmt.on_conflict_do_update(
        index_elements=[RateLimit.key, RateLimit.window_start],
        set_={"count": RateLimit.count + 1},
    ).returning(RateLimit.count)
    count = (await session.execute(stmt)).scalar_one()
    return count > limit


def retry_after_seconds(now: datetime) -> int:
    """Whole seconds until the current window ends, at least 1: the Retry-After value."""
    return max(1, math.ceil((window_start(now) + WINDOW - now).total_seconds()))
