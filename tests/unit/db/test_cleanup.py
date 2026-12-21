"""Committed data must not leak between tests, whichever db fixture a test uses.

The two tests run in file order: the first commits through its own session, the
second checks that nothing survived.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.db.models import User


async def test_commit_through_own_session(sessionmaker: async_sessionmaker[AsyncSession]):
    async with sessionmaker() as session:
        session.add(User(id="u_leak", email="leak@x.in"))
        await session.commit()


async def test_previous_commit_was_truncated(sessionmaker: async_sessionmaker[AsyncSession]):
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0
