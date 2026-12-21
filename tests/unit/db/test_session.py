"""Engine settings: database errors must not carry user text into logs or messages."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.config import get_settings
from twiggy.db.session import get_engine, make_engine


async def test_database_errors_hide_bound_parameters(
    sessionmaker: async_sessionmaker[AsyncSession],
):
    """SQLAlchemy would otherwise append `[parameters: (...)]` to the error text.

    Only SQLAlchemy's rendering is covered: a driver or server message that quotes a
    value itself (asyncpg's "invalid input for query argument") is outside its reach.
    """
    secret = "SECRET-user-text"
    async with sessionmaker() as s:
        with pytest.raises(DBAPIError) as caught:
            await s.execute(text("SELECT CAST(:value AS text), 1 / 0"), {"value": secret})
    assert "division by zero" in str(caught.value)
    assert secret not in str(caught.value)
    assert "parameters hidden" in str(caught.value)


def test_every_engine_hides_parameters():
    engine = make_engine(get_settings().TEST_DATABASE_URL)
    assert engine.sync_engine.hide_parameters is True
    assert get_engine().sync_engine.hide_parameters is True
