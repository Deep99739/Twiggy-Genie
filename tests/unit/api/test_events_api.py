"""GET /api/events on the whole app, served by a real uvicorn in this process.

In this process, so a test can count every SQL statement the server runs: the claim that
matters is that an open stream with nothing happening makes none.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
import uvicorn
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import wait_until
from tests.e2e.test_events import VEG, Stream, bearer, open_stream
from tests.support import sql_statements
from twiggy.api import events as events_api
from twiggy.api.app import create_app
from twiggy.core.live import Subscription, open_streams

FETCH = {"X-Requested-With": "fetch"}


@pytest_asyncio.fixture
async def app_url(sessionmaker: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    config = uvicorn.Config(
        create_app(sessionmaker=sessionmaker), host="127.0.0.1", port=0, log_level="warning"
    )
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())

    async def started() -> bool:
        return server.started

    assert await wait_until(started, within=10, interval=0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await serving


async def _mint(url: str) -> tuple[str, str]:
    """A fresh veg user: (user id, bearer token)."""
    async with httpx.AsyncClient(base_url=url) as http:
        r = await http.post("/api/eval/token", json=VEG)
    assert r.status_code == 200, r.text
    return r.json()["user_id"], r.json()["token"]


async def _pings(stream: Stream, count: int) -> None:
    """Read until `count` keep-alive comments have come, with no event among them."""
    async for line in stream._lines:
        assert not line.startswith("event:"), line
        count -= line.startswith(": ping")
        if count == 0:
            return
    raise AssertionError("the stream ended")


async def test_an_idle_stream_makes_no_database_queries(
    app_url: str, sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_api, "PING_SECONDS", 1)
    _, token = await _mint(app_url)
    async with open_stream(app_url, token) as stream:
        assert (await stream.next())[0] == "cart"
        with sql_statements(sessionmaker) as statements:
            async with asyncio.timeout(10):
                await _pings(stream, 4)  # four seconds, and the connection is still live
            assert statements == []
            # Still listening: the next change arrives, and the counter does count.
            async with httpx.AsyncClient(base_url=app_url, headers=bearer(token)) as http:
                await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
            await stream.until("cart", lambda c: c["item_count"] == 1, within=2)
            assert statements != []


async def test_someone_elses_change_does_not_wake_a_stream(
    app_url: str, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    (_, token), (_, other) = await _mint(app_url), await _mint(app_url)
    async with open_stream(app_url, token) as stream:
        assert (await stream.next())[0] == "cart"
        async with httpx.AsyncClient(base_url=app_url, headers=bearer(other)) as http:
            added = await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
            assert added.status_code == 200, added.text
        with sql_statements(sessionmaker) as statements, pytest.raises(TimeoutError):
            await stream.next(within=1)
        assert statements == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PATCH", "/api/v1/profile", {"budget": 500}),
        ("POST", "/api/v1/addresses", {"label": "Work", "line": "1 MG Road", "city": "Bengaluru"}),
        ("DELETE", "/api/v1/cart", {}),
    ],
)
async def test_every_write_wakes_the_stream_and_a_read_does_not(
    app_url: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    body: dict[str, object],
) -> None:
    woken: list[str] = []
    for module in ("twiggy.api.v1", "twiggy.mcp.tools"):
        monkeypatch.setattr(f"{module}.notify", woken.append)
    user_id, token = await _mint(app_url)
    async with httpx.AsyncClient(base_url=app_url, headers=bearer(token)) as http:
        for read in ("/api/v1/profile", "/api/v1/addresses", "/api/v1/cart", "/api/v1/orders"):
            assert (await http.get(read)).status_code == 200
        assert woken == []
        r = await http.request(method, path, json=body)
        assert r.status_code == 200, r.text
        assert woken == [user_id]
        # Refused, so nothing changed and nobody is woken.
        refused = await http.patch("/api/v1/profile", json={"diet": "no such diet"})
        assert refused.status_code == 400
        assert woken == [user_id]


async def test_each_stream_first_says_whose_it_is(app_url: str) -> None:
    """After the browser signs in as someone else, its next stream names the new user
    before it carries anything of theirs."""
    async with httpx.AsyncClient(base_url=app_url, timeout=30) as browser:
        for name in ("Asha", "Ravi"):
            account = {
                "email": f"live-{secrets.token_hex(6)}@example.in",
                "password": "correct horse 1",
                "name": name,
            }
            signed = await browser.post("/api/auth/signup", json=account)
            assert signed.status_code == 200, signed.text
            async with browser.stream("GET", "/api/events") as response:
                stream = Stream(response)
                assert await stream.next() == ("user", {"user_id": signed.json()["user_id"]})
                assert (await stream.next())[0] == "cart"


async def test_revoking_or_logging_out_ends_only_the_streams_opened_with_it(app_url: str) -> None:
    async with httpx.AsyncClient(base_url=app_url, timeout=30) as browser:
        account = {
            "email": f"live-{secrets.token_hex(6)}@example.in",
            "password": "correct horse 1",
            "name": "A",
        }
        signed = await browser.post("/api/auth/signup", json=account)
        assert signed.status_code == 200, signed.text
        first, second = [
            (await browser.post("/api/v1/tokens", json={"label": label})).json()
            for label in ("first", "second")
        ]
        async with (
            open_stream(app_url, first["token"]) as by_first,
            open_stream(app_url, second["token"]) as by_second,
            browser.stream("GET", "/api/events") as response,
        ):
            by_cookie = Stream(response)
            assert await by_cookie.next() == ("user", {"user_id": signed.json()["user_id"]})
            for stream in (by_first, by_second, by_cookie):
                assert (await stream.next())[0] == "cart"

            await browser.delete(f"/api/v1/tokens/{first['id']}", headers=FETCH)
            assert await by_first.ended(within=2)
            await browser.post("/api/auth/logout", json={})
            assert await by_cookie.ended(within=2)

            # The other token still works, and its stream still hears of changes.
            async with httpx.AsyncClient(base_url=app_url, headers=bearer(second["token"])) as http:
                await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
            await by_second.until("cart", lambda c: c["item_count"] == 1, within=2)


async def test_a_disconnect_unsubscribes_and_frees_the_slot(app_url: str) -> None:
    user_id, token = await _mint(app_url)
    async with open_stream(app_url, token) as stream:
        assert (await stream.next())[0] == "cart"
        assert open_streams(user_id) == 1

    async def freed() -> bool:
        return open_streams(user_id) == 0

    assert await wait_until(freed, within=2, interval=0.01)


async def test_streams_that_never_finish_ending_are_bounded(app_url: str) -> None:
    """A client that opens streams and reads nothing: each is told to end, and none has."""
    user_id, token = await _mint(app_url)
    stuck = [Subscription(user_id) for _ in range(events_api.MOST_STREAMS_UNCLOSED)]
    try:
        async with httpx.AsyncClient(base_url=app_url, headers=bearer(token)) as http:
            r = await http.get("/api/events")
        assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_streams"
        assert int(r.headers["retry-after"]) > 0
    finally:
        for changes in stuck:
            changes.close()
    async with open_stream(app_url, token) as stream:
        assert (await stream.next())[0] == "cart"


async def test_a_client_lost_before_the_first_byte_frees_the_place() -> None:
    changes = Subscription("usr_lost")

    async def body() -> AsyncIterator[bytes]:
        yield b"never read"

    async def lost(_: object) -> None:
        raise OSError("gone")

    async def receive() -> dict[str, str]:
        await asyncio.sleep(60)
        return {"type": "http.disconnect"}

    response = events_api.LiveResponse(body(), changes)
    with pytest.raises(BaseException):  # noqa: B017, PT011 - whatever the server is told
        await response({"type": "http", "method": "GET"}, receive, lost)
    assert open_streams("usr_lost") == 0
