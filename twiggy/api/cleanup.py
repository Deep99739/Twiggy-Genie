"""Runs twiggy.core.cleanup in the background, for as long as the app does.

Not as the app starts, which would slow its first requests, and only once a day after that: a
database that sleeps when idle is woken by every run. A run that fails is logged, and the
next one tries again.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.core.cleanup import clean_up
from twiggy.db.session import get_sessionmaker

logger = logging.getLogger(__name__)

FIRST_AFTER_SECONDS = 120.0
EVERY_SECONDS = 24 * 60 * 60.0


async def _run(
    maker: async_sessionmaker[AsyncSession] | None,
    now: Callable[[], datetime],
    first: float,
    every: float,
) -> None:
    await asyncio.sleep(first)
    while True:
        try:
            async with (maker or get_sessionmaker())() as session:
                deleted = await clean_up(session, now())
                await session.commit()
            logger.info("cleaned up old rows: %s", deleted)
        except Exception as e:
            logger.warning("could not clean up old rows (%s)", type(e).__name__)
        await asyncio.sleep(every)


@contextlib.asynccontextmanager
async def cleaning_up(
    maker: async_sessionmaker[AsyncSession] | None,
    now: Callable[[], datetime],
    *,
    first: float = FIRST_AFTER_SECONDS,
    every: float = EVERY_SECONDS,
) -> AsyncIterator[None]:
    """Around the app's life. `maker` None is DATABASE_URL's, as for `create_app`."""
    task = asyncio.create_task(_run(maker, now, first, every))
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
