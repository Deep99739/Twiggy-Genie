"""End-to-end fixtures: a real server on a real port, driven by the real MCP client.

`live_server` starts the production app (`uvicorn --factory twiggy.api.app:create_app`)
in its own process, on a free port, with its own environment: DATABASE_URL is the seeded
test database, orders move at one simulated minute per second, INTERNAL_TOKEN_SECRET
is a fixed test value, APP_URL and INTERNAL_MCP_URL are the server's own base URL (Genie
loops back to `{INTERNAL_MCP_URL}/mcp`), and Genie takes scripted mock models
(ALLOW_MOCK_MODELS=1) with no provider keys at all, so a turn that forgets its script
fails instead of calling Groq.
Nothing about it depends on this process's settings, so test order, monkeypatching and
parallel runs cannot change how it behaves.

Set BASE_URL to point the same tests at a server that is already running (a deployment,
say); no local server is started then. Either way the tests only talk HTTP to `base_url`.
"""

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp_types import CallToolResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.config import get_settings
from twiggy.core.tokens import mint_internal_token

HOST = "127.0.0.1"
ROOT = Path(__file__).resolve().parents[2]
TEST_INTERNAL_SECRET = "e2e-internal-token-secret"
STARTUP_SECONDS = 30

MintUser = Callable[..., Awaitable[dict[str, Any]]]
MintToken = Callable[..., Awaitable[str]]
MintInternal = Callable[[str, datetime], str]
McpFactory = Callable[[str], AbstractAsyncContextManager[Client[StreamableHttpTransport]]]


def remote() -> bool:
    """True when the tests target an already-running server at BASE_URL."""
    return bool(os.environ.get("BASE_URL"))


MINT_ATTEMPTS = 5


async def post_token(base_url: str, profile: dict[str, Any]) -> httpx.Response:
    """POST /api/eval/token, waiting out its per-IP rate limit (a deployment keeps count)."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.post("/api/eval/token", json=profile)
        for _ in range(MINT_ATTEMPTS):
            if r.status_code != 429:
                break
            await asyncio.sleep(int(r.headers.get("retry-after", "5")))
            r = await http.post("/api/eval/token", json=profile)
    return r


async def sign_up(http: httpx.AsyncClient, body: dict[str, Any]) -> httpx.Response:
    """POST /api/auth/signup, waiting out its per-IP rate limit like `post_token`."""
    r = await http.post("/api/auth/signup", json=body)
    for _ in range(MINT_ATTEMPTS):
        if r.status_code != 429:
            break
        await asyncio.sleep(int(r.headers.get("retry-after", "5")))
        r = await http.post("/api/auth/signup", json=body)
    return r


# Tests that need the local server's database, or a rate-limit count that starts at zero
# (the local database is wiped after every test; a deployment keeps counting).
local_only = pytest.mark.skipif(
    remote(), reason="BASE_URL is set: needs the local database or fresh rate-limit counts"
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _server_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        DATABASE_URL=get_settings().TEST_DATABASE_URL,
        ORDER_SIM_SECONDS_PER_MINUTE="1",
        INTERNAL_TOKEN_SECRET=TEST_INTERNAL_SECRET,
        ALLOW_MOCK_MODELS="1",
        # Empty, so they override any keys in .env: the server cannot reach a provider.
        GROQ_API_KEYS="",
        GEMINI_API_KEYS="",
        # No test may reach the real weather service.
        WEATHER_ENABLED="false",
        # No web app, built or not: these tests see the API alone, whatever is in
        # web/dist. tests/e2e/test_web_app.py points this at its own stand-in build.
        WEB_DIST_DIR=str(ROOT / "tests" / "no-web-build"),
        PYTHONUNBUFFERED="1",
    )
    return env


def _wait_for_health(url: str, proc: subprocess.Popen[bytes], log: Path) -> None:
    deadline = time.monotonic() + STARTUP_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            if httpx.get(f"{url}/api/health", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    tail = log.read_text(errors="replace")[-4000:]
    pytest.fail(f"the live server did not become healthy at {url}:\n{tail}")


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)


@dataclass(frozen=True)
class Server:
    url: str
    proc: subprocess.Popen[bytes]
    log: Path


@contextmanager
def run_server(tmp_path_factory: pytest.TempPathFactory, **env: str) -> Iterator[str]:
    """Start the app in its own uvicorn process; yield its base URL; stop it after.

    `env` adds to (or overrides) the server environment from `_server_env`.
    """
    with run_server_process(tmp_path_factory, **env) as server:
        yield server.url


@contextmanager
def run_server_process(tmp_path_factory: pytest.TempPathFactory, **env: str) -> Iterator[Server]:
    """`run_server`, for a test that stops or kills the process itself or reads its log."""
    port = _free_port()
    url = f"http://{HOST}:{port}"
    log = tmp_path_factory.mktemp("live-server") / "uvicorn.log"
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "--factory",
        "twiggy.api.app:create_app",
        "--host",
        HOST,
        "--port",
        str(port),
        "--log-level",
        "warning",
    ]
    with log.open("wb") as out:
        proc = subprocess.Popen(
            command,
            cwd=ROOT,
            env={**_server_env(), "APP_URL": url, "INTERNAL_MCP_URL": url, **env},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_for_health(url, proc, log)
            yield Server(url=url, proc=proc, log=log)
        finally:
            _stop(proc)


@pytest.fixture(scope="session")
def live_server(
    sessionmaker: async_sessionmaker[AsyncSession], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    """The app in its own uvicorn process on the test database. Yields its base URL.

    Depends on `sessionmaker` so the test database is migrated and seeded first, and so
    the per-test truncation in tests/conftest.py cleans up what each e2e test created.
    """
    if remote():
        pytest.skip("BASE_URL is set: testing the server there, not a local one")
    with run_server(tmp_path_factory) as url:
        yield url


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
        r = await post_token(base_url, profile)
        assert r.status_code == 200, r.text
        return r.json()

    return _mint


@pytest.fixture
def mint_token(mint_user: MintUser) -> MintToken:
    """`await mint_token(**profile)`: a fresh user's bearer token."""

    async def _mint(**profile: Any) -> str:
        return (await mint_user(**profile))["token"]

    return _mint


@dataclass(frozen=True)
class EvalUser:
    """A user minted through POST /api/eval/token."""

    user_id: str
    token: str
    profile: dict[str, Any]


MakeEvalUser = Callable[..., Awaitable[EvalUser]]


@pytest.fixture
def make_eval_user(mint_user: MintUser) -> MakeEvalUser:
    """`await make_eval_user(diet="veg", ...)`: a fresh user from POST /api/eval/token."""

    async def _make(**profile: Any) -> EvalUser:
        body = await mint_user(**profile)
        return EvalUser(user_id=body["user_id"], token=body["token"], profile=body["profile"])

    return _make


@pytest_asyncio.fixture
async def eval_user(make_eval_user: MakeEvalUser) -> EvalUser:
    """A veg, peanut-allergic Bengaluru user from POST /api/eval/token: `user_id`, `token`."""
    return await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru")


@pytest.fixture
def genie_loopback(live_server: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Point this process's Genie client at the live server, as the server points its own.

    APP_URL and INTERNAL_MCP_URL are the live server and INTERNAL_TOKEN_SECRET its test
    secret, so the `twi_` tokens `connect_twiggy` mints here are ones that server accepts.
    Local server only.
    """
    monkeypatch.setenv("APP_URL", live_server)
    monkeypatch.setenv("INTERNAL_MCP_URL", live_server)
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", TEST_INTERNAL_SECRET)
    get_settings.cache_clear()
    yield live_server
    get_settings.cache_clear()  # monkeypatch restores the variables after this


@pytest.fixture
def allow_mock_models(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """ALLOW_MOCK_MODELS=1 in this process for one test (never set in production)."""
    monkeypatch.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def mint_internal(monkeypatch: pytest.MonkeyPatch) -> Iterator[MintInternal]:
    """`mint_internal(user_id, now)`: a `twi_` token the local live server accepts.

    Signs with the live server's test secret through a settings override scoped to the
    test. Needs the local server: a remote one has a secret the tests do not know.
    """
    if remote():
        pytest.skip("BASE_URL is set: the remote server's INTERNAL_TOKEN_SECRET is unknown")
    monkeypatch.setenv("INTERNAL_TOKEN_SECRET", TEST_INTERNAL_SECRET)
    get_settings.cache_clear()
    yield mint_internal_token
    get_settings.cache_clear()  # monkeypatch restores the variable after this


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
