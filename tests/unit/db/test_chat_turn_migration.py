"""Migration 0015, down and up again, over a chat that is already there."""

import asyncio
from collections.abc import AsyncIterator, Callable

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import ROOT
from tests.support import Clock
from twiggy.config import get_settings
from twiggy.core.users import create_eval_user
from twiggy.db.models import ChatTurn


async def _migrate(to: Callable[[Config, str], None], revision: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = get_settings().TEST_DATABASE_URL
    config.attributes["skip_logging"] = True
    await asyncio.to_thread(to, config, revision)


@pytest.fixture
async def before_0015(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[None]:
    await _migrate(command.downgrade, "0014")
    yield
    await _migrate(command.upgrade, "head")


async def test_turns_from_before_are_done(
    sessionmaker: async_sessionmaker[AsyncSession], before_0015: None, clock: Clock
):
    async with sessionmaker() as s:
        user = await create_eval_user(s, {"diet": "veg", "city": "Pune"}, clock.now())
        await s.execute(
            text(
                "INSERT INTO chat_turns (id, user_id, chat_id, user_text, parts, model_messages)"
                " VALUES ('turn_a', :u, 'chat_1', 'hi', '[]', '[]'),"
                " ('turn_b', :u, 'chat_1', 'hi again', '[]', '[]')"
            ),
            {"u": user.user_id},
        )
        await s.commit()

    await _migrate(command.upgrade, "head")
    async with sessionmaker() as s:
        kept = (await s.scalars(select(ChatTurn).order_by(ChatTurn.id))).all()
        assert [(t.id, t.status, t.message_id, t.trace_id) for t in kept] == [
            ("turn_a", "done", None, None),
            ("turn_b", "done", None, None),
        ]
        kept[1].status = "running"
        await s.commit()

    # Down again keeps every message, a running one too.
    await _migrate(command.downgrade, "0014")
    async with sessionmaker() as s:
        assert await s.scalar(text("SELECT count(*) FROM chat_turns")) == 2
        await s.execute(text("DELETE FROM chat_turns"))
        await s.commit()
