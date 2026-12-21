"""/api/health: liveness by default, a database round trip with ?db=1; and logging setup."""

import logging

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.api.app import create_app
from twiggy.db.session import make_engine, make_sessionmaker


async def test_health_without_db_never_touches_the_database(client: AsyncClient):
    r = await client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


async def test_health_with_db_checks_the_database(client: AsyncClient):
    r = await client.get("/api/health", params={"db": "1"})
    assert r.status_code == 200 and r.json() == {"ok": True, "db": True}


async def test_health_is_503_when_the_database_is_down(caplog: pytest.LogCaptureFixture):
    # Nothing listens on port 1; the password must never reach the log.
    engine = make_engine(
        "postgresql+asyncpg://twiggy:hunter2-not-real@127.0.0.1:1/none",
        connect_args={"timeout": 2},
    )
    down: async_sessionmaker[AsyncSession] = make_sessionmaker(engine)
    app = create_app(sessionmaker=down)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            alive = await c.get("/api/health")
            ready = await c.get("/api/health", params={"db": "true"})
    finally:
        await engine.dispose()
    assert alive.status_code == 200
    assert ready.status_code == 503 and ready.json() == {"ok": False, "db": False}
    assert "database unreachable" in caplog.text
    assert "hunter2" not in caplog.text


def test_create_app_sets_the_package_log_level(monkeypatch: pytest.MonkeyPatch):
    from twiggy.config import get_settings

    monkeypatch.setenv("LOG_LEVEL", "warning")
    get_settings.cache_clear()
    try:
        create_app()
        assert logging.getLogger("twiggy").level == logging.WARNING
    finally:
        get_settings.cache_clear()
        logging.getLogger("twiggy").setLevel(logging.NOTSET)
