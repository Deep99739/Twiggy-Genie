import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, MetaData, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from twiggy.config import get_settings
from twiggy.db.models import Base
from twiggy.db.session import make_sessionmaker

ROOT = Path(__file__).resolve().parent.parent

# Reference data loaded once per run; everything else is wiped after each test.
KEEP_TABLES = {"restaurants", "dishes"}


def _drop_everything(conn: Connection) -> None:
    # Reflect rather than use Base.metadata so stale tables and alembic_version go too.
    metadata = MetaData()
    metadata.reflect(conn)
    metadata.drop_all(conn)


def _upgrade_head(url: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["skip_logging"] = True
    command.upgrade(config, "head")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    url = get_settings().TEST_DATABASE_URL
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(_drop_everything)
    # env.py drives its own event loop, so run Alembic off this one.
    await asyncio.to_thread(_upgrade_head, url)
    yield make_sessionmaker(engine)
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate_after_db_tests(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """After any test that touches the database (directly or via `db`), wipe user data.

    Autouse fixtures set up first and tear down last, so every session the test
    opened is closed by the time this runs. Tests without the database skip it.
    """
    yield
    if "sessionmaker" not in request.fixturenames:
        return
    # Already set up for this test; fetching it here does not create anything.
    sessionmaker: async_sessionmaker[AsyncSession] = request.getfixturevalue("sessionmaker")
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name not in KEEP_TABLES)
    async with sessionmaker() as session:
        await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await session.commit()


@pytest_asyncio.fixture
async def db(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with sessionmaker() as session:
        yield session


class Clock:
    """Controllable clock for tests: starts at a fixed instant, moves only when told."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> Clock:
    return Clock(datetime(2026, 12, 21, 10, 0, tzinfo=UTC))
