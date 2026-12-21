"""The /mcp guard's limits: requests per token per minute, and the request body size."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.api.app import create_app
from twiggy.config import get_settings
from twiggy.core.users import create_eval_user
from twiggy.mcp.server import MCP_MAX_BODY_BYTES, RequestCounter

HDR = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
RPC = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
LIMIT = 3


def test_counter_limits_each_key_per_window():
    counter = RequestCounter(2)
    t = datetime(2026, 12, 21, 10, 0, 10, tzinfo=UTC)
    assert [counter.hit("a", t), counter.hit("a", t)] == [None, None]
    assert counter.hit("a", t) == 50  # seconds left in this minute
    assert counter.hit("b", t) is None  # another token has its own count
    assert counter.hit("a", t + timedelta(minutes=1)) is None  # a new window starts afresh


@pytest.fixture
def low_limit(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("MCP_RATE_PER_MINUTE", str(LIMIT))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@asynccontextmanager
async def _guarded(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    """The app with FastMCP's lifespan running (entered and left in the test's own task)."""
    app = create_app(sessionmaker=sessionmaker)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c,
    ):
        yield c


async def _token(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> str:
    async with sessionmaker() as s:
        user = await create_eval_user(s, {}, clock.now())
        await s.commit()
    return user.token


async def test_each_token_is_rate_limited(
    low_limit: None, sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    token, other = await _token(sessionmaker, clock), await _token(sessionmaker, clock)
    # The guard counts in real one-minute windows; start well inside one.
    if time.time() % 60 > 50:
        await asyncio.sleep(60 - time.time() % 60 + 0.5)
    auth = {**HDR, "authorization": f"Bearer {token}", "origin": "http://localhost:6274"}
    async with _guarded(sessionmaker) as guarded:
        answers = [await guarded.post("/mcp", headers=auth, json=RPC) for _ in range(LIMIT + 2)]
        fresh = {**HDR, "authorization": f"Bearer {other}"}
        other_token = await guarded.post("/mcp", headers=fresh, json=RPC)
    assert [r.status_code for r in answers] == [200] * LIMIT + [429, 429]
    limited = answers[-1]
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    assert limited.json()["error"] == "rate_limited"
    assert "access-control-allow-origin" in limited.headers  # readable by browser clients
    assert other_token.status_code == 200  # each token has its own count


async def test_body_over_the_cap_is_413(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    auth = {**HDR, "authorization": f"Bearer {await _token(sessionmaker, clock)}"}
    big = (
        b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{"pad":"'
        + b"x" * MCP_MAX_BODY_BYTES
        + b'"}}'
    )

    async def chunks() -> AsyncIterator[bytes]:  # no content-length: counted as it arrives
        for start in range(0, len(big), 16 * 1024):
            yield big[start : start + 16 * 1024]

    async with _guarded(sessionmaker) as guarded:
        declared = await guarded.post("/mcp", headers=auth, content=big)
        streamed = await guarded.post("/mcp", headers=auth, content=chunks())
        unauthenticated = await guarded.post("/mcp", headers=HDR, content=big)
        normal = await guarded.post("/mcp", headers=auth, json=RPC)
    assert declared.status_code == 413 and declared.json()["error"] == "request_too_large"
    assert streamed.status_code == 413
    assert unauthenticated.status_code == 401  # no token: refused before the body is read
    assert normal.status_code == 200 and normal.json()["result"]["tools"]
