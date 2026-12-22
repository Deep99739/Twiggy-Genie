"""Engine settings: database errors must not carry user text into logs or messages."""

import ssl
from typing import Any

import pytest
from sqlalchemy import URL, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.config import get_settings
from twiggy.db import session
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


def test_a_checked_connection_uses_this_machines_trusted_certificates(
    monkeypatch: pytest.MonkeyPatch,
):
    made: dict[str, Any] = {}

    def record(url: URL, **kwargs: Any) -> None:
        made.update(kwargs, url=url)

    monkeypatch.setattr(session, "create_async_engine", record)
    make_engine("postgresql+asyncpg://app:pw@db.example.com/x?ssl=verify-full")
    context = made["connect_args"]["ssl"]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert "ssl" not in made["url"].query
