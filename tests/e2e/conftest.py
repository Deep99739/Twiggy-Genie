"""End-to-end fixtures: a real server on a real port, driven by the real MCP client.

`live_server` runs uvicorn on 127.0.0.1:8765 in a background thread, on the seeded test
database. Set BASE_URL to point the same tests at a server that is already running (a
deployment, say); the local server is then not started and nothing local is touched.

The live server shares this process's settings, so it sets ORDER_SIM_SECONDS_PER_MINUTE
and INTERNAL_TOKEN_SECRET in the environment for as long as it runs. End-to-end tests are
moved to the end of the run so those values never reach a unit test.
"""

import asyncio
import os
import socket
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp_types import CallToolResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.pool import NullPool

from twiggy.api.app import create_app
from twiggy.config import get_settings
from twiggy.db.session import make_engine, make_sessionmaker

HOST = "127.0.0.1"
PORT = 8765
E2E_DIR = Path(__file__).resolve().parent
TEST_INTERNAL_SECRET = "e2e-internal-token-secret"
LIVE_ENV = {
    "ORDER_SIM_SECONDS_PER_MINUTE": "1",
    "INTERNAL_TOKEN_SECRET": TEST_INTERNAL_SECRET,
}

MintUser = Callable[..., Awaitable[dict[str, Any]]]
MintToken = Callable[..., Awaitable[str]]
McpFactory = Callable[[str], AbstractAsyncContextManager[Client[StreamableHttpTransport]]]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run end-to-end tests after everything else (stable order otherwise)."""
    items.sort(key=lambda item: Path(str(item.path)).is_relative_to(E2E_DIR))


def remote() -> bool:
    """True when the tests target an already-running server at BASE_URL."""
    return bool(os.environ.get("BASE_URL"))


def _port_is_free() -> bool:
    with socket.socket() as s:
        return s.connect_ex((HOST, PORT)) != 0


@pytest.fixture(scope="session")
def live_server(sessionmaker: async_sessionmaker[AsyncSession]) -> Iterator[str]:
    """uvicorn on 127.0.0.1:8765, on the test database. Yields its base URL.

    Depends on `sessionmaker` so the test database is migrated and seeded first, and so
    the per-test truncation in tests/conftest.py cleans up what each e2e test created.
    """
    if remote():
        pytest.skip("BASE_URL is set: testing the server there, not a local one")
    if not _port_is_free():
        pytest.fail(f"port {PORT} is in use; stop whatever is listening on it")

    saved = {name: os.environ.get(name) for name in LIVE_ENV}
    os.environ.update(LIVE_ENV)
    get_settings.cache_clear()

    # Its own engine: asyncpg connections belong to one event loop, and the server runs
    # its own loop in its own thread. NullPool leaves nothing to dispose across loops.
    engine = make_engine(get_settings().TEST_DATABASE_URL, poolclass=NullPool)
    app = create_app(sessionmaker=make_sessionmaker(engine))
    server = uvicorn.Server(
        uvicorn.Config(app, host=HOST, port=PORT, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                pytest.fail("the live server did not start")
            time.sleep(0.05)
        yield f"http://{HOST}:{PORT}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        get_settings.cache_clear()


@pytest.fixture
def base_url(request: pytest.FixtureRequest) -> str:
    """BASE_URL if set, else the local live server's URL."""
    if remote():
        return os.environ["BASE_URL"].rstrip("/")
    return request.getfixturevalue("live_server")


@pytest.fixture
def mint_user(base_url: str) -> MintUser:
    """`await mint_user(diet="veg", ...)`: POST /api/eval/token, the whole JSON answer."""

    async def _mint(**profile: Any) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
            r = await http.post("/api/eval/token", json=profile)
        assert r.status_code == 200, r.text
        return r.json()

    return _mint


@pytest.fixture
def mint_token(mint_user: MintUser) -> MintToken:
    """`await mint_token(**profile)`: a fresh user's bearer token."""

    async def _mint(**profile: Any) -> str:
        return (await mint_user(**profile))["token"]

    return _mint


@pytest.fixture
def mcp(base_url: str) -> McpFactory:
    """`async with mcp(token) as client:` the official client over Streamable HTTP."""

    @asynccontextmanager
    async def _connect(token: str) -> AsyncIterator[Client[StreamableHttpTransport]]:
        transport = StreamableHttpTransport(f"{base_url}/mcp", auth=token)
        async with Client(transport, timeout=30) as client:
            yield client

    return _connect


async def call_result(
    client: Client[StreamableHttpTransport], name: str, **args: Any
) -> CallToolResult:
    """The raw MCP result of one tool call: content, structuredContent and isError."""
    return await client.call_tool_mcp(name, args)


async def call(client: Client[StreamableHttpTransport], name: str, **args: Any) -> dict[str, Any]:
    """One tool call's `structuredContent`, whether it succeeded or not."""
    result = await call_result(client, name, **args)
    assert result.structured_content is not None, result
    return result.structured_content


async def wait_until(
    probe: Callable[[], Awaitable[bool]], *, within: float, interval: float = 1.0
) -> bool:
    """Poll `probe` until it returns True or `within` seconds pass."""
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if await probe():
            return True
        await asyncio.sleep(interval)
    return await probe()
