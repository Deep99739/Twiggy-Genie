"""GET /api/events end to end: the live cart and order stream on a real server.

The server moves orders at one simulated minute per second, so status changes arrive
within a few seconds. Each stream is read with httpx; events are `event:` and `data:`
lines ended by a blank line, and `:` lines are pings.
"""

import asyncio
import json
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx

from tests.e2e.conftest import McpFactory, MintToken, call, sign_up, wait_until
from twiggy.api.events import MAX_STREAMS_PER_USER

VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
STATUS_ORDER = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class Stream:
    """One open /api/events response, read event by event."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self._lines = response.aiter_lines()

    async def next(self, *, within: float = 5.0) -> tuple[str, dict[str, Any]]:
        """The next event as (name, data), skipping pings."""
        name, data = "message", []
        async with asyncio.timeout(within):
            async for line in self._lines:
                if line == "":
                    if data:
                        return name, json.loads("\n".join(data))
                    name = "message"
                elif line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
        raise AssertionError("the stream ended")

    async def ended(self, *, within: float) -> bool:
        """True once the server ends the stream (pings and events before that are skipped)."""
        try:
            async with asyncio.timeout(within):
                async for _ in self._lines:
                    pass
        except TimeoutError:
            return False
        return True

    async def until(self, name: str, test: Any, *, within: float) -> dict[str, Any]:
        """The first `name` event whose data passes `test`, within `within` seconds."""
        deadline = time.monotonic() + within
        while (left := deadline - time.monotonic()) > 0:
            got, data = await self.next(within=left)
            if got == name and test(data):
                return data
        raise AssertionError(f"no matching {name!r} event within {within} s")


@asynccontextmanager
async def open_stream(base_url: str, token: str) -> AsyncIterator[Stream]:
    async with (
        httpx.AsyncClient(base_url=base_url, timeout=30) as http,
        http.stream("GET", "/api/events", headers=bearer(token)) as r,
    ):
        assert r.status_code == 200, await r.aread()
        stream = Stream(r)
        assert (await stream.next())[0] == "user"  # whose stream it is comes first
        yield stream


async def test_stream_sends_cart_then_updates(base_url: str, mint_token: MintToken) -> None:
    token = await mint_token(**VEG)
    async with open_stream(base_url, token) as stream:
        assert stream.response.headers["content-type"].startswith("text/event-stream")
        assert stream.response.headers["cache-control"] == "no-cache"
        assert stream.response.headers["x-accel-buffering"] == "no"
        name, cart = await stream.next()
        assert name == "cart" and cart["lines"] == [] and cart["item_count"] == 0

        async with httpx.AsyncClient(base_url=base_url, headers=bearer(token)) as http:
            added = await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
            assert added.status_code == 200, added.text
        cart = await stream.until("cart", lambda c: len(c["lines"]) == 1, within=3)
        assert cart["lines"][0]["dish_id"] == "D0001"
        assert cart["restaurant"]["name"] and cart["bill"]["total"] >= 343


async def test_stream_hears_of_a_change_made_through_mcp(
    base_url: str, mint_token: MintToken, mcp: McpFactory
) -> None:
    token = await mint_token(**VEG)
    async with open_stream(base_url, token) as stream, mcp(token) as assistant:
        assert (await stream.next())[0] == "cart"
        assert (await call(assistant, "add_to_cart", dish_id="D0001"))["ok"] is True
        cart = await stream.until("cart", lambda c: len(c["lines"]) == 1, within=3)
        assert cart["lines"][0]["dish_id"] == "D0001"


async def test_stream_sends_order_status_changes(base_url: str, mint_token: MintToken) -> None:
    token = await mint_token(**VEG)
    async with httpx.AsyncClient(base_url=base_url, headers=bearer(token), timeout=30) as http:
        assert (await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})).status_code == 200
        preview = await http.post("/api/v1/orders/preview")
        assert preview.status_code == 200, preview.text
        placed = await http.post(
            "/api/v1/orders", json={"confirmation_id": preview.json()["confirmation_id"]}
        )
        assert placed.status_code == 200, placed.text
        order_id = placed.json()["order"]["order_id"]

    async with open_stream(base_url, token) as stream:
        seen: list[str] = []
        deadline = time.monotonic() + 8
        while "PREPARING" not in seen and time.monotonic() < deadline:
            name, data = await stream.next(within=deadline - time.monotonic())
            if name == "order":
                assert data["order_id"] == order_id
                assert data["restaurant"]["name"] and data["lines"]
                seen.append(data["status"])
        # Each status once, in lifecycle order.
        assert "PREPARING" in seen, seen
        assert seen == sorted(set(seen), key=STATUS_ORDER.index), seen


async def test_stream_requires_auth(base_url: str) -> None:
    async with httpx.AsyncClient(base_url=base_url) as http:
        r = await http.get("/api/events")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "unauthorized"
        r = await http.get("/api/events", headers=bearer("twg_not-a-token"))
        assert r.status_code == 401


async def test_a_stream_too_many_takes_the_oldest_ones_place(
    base_url: str, mint_token: MintToken
) -> None:
    """A page just opened always gets its stream: the host may not have said that the pages
    before it are gone, and those would hold every place for minutes."""
    token, other = await mint_token(**VEG), await mint_token(**VEG)
    async with (
        open_stream(base_url, other) as theirs,
        open_stream(base_url, token) as oldest,
        AsyncExitStack() as opened,
    ):
        assert (await theirs.next())[0] == (await oldest.next())[0] == "cart"
        rest = []
        for _ in range(MAX_STREAMS_PER_USER):  # one more than there is room for
            stream = await opened.enter_async_context(open_stream(base_url, token))
            assert (await stream.next())[0] == "cart"
            rest.append(stream)
        assert await oldest.ended(within=2)
        # The others, and another user's, still hear of changes.
        async with httpx.AsyncClient(base_url=base_url, headers=bearer(token)) as http:
            await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
        for stream in rest:
            await stream.until("cart", lambda c: c["item_count"] == 1, within=2)
        async with httpx.AsyncClient(base_url=base_url, headers=bearer(other)) as http:
            await http.post("/api/v1/cart/items", json={"dish_id": "D0001"})
        await theirs.until("cart", lambda c: c["item_count"] == 1, within=2)


async def test_closing_a_stream_frees_it(base_url: str, mint_token: MintToken) -> None:
    token = await mint_token(**VEG)
    for _ in range(10):
        async with open_stream(base_url, token) as stream:
            assert (await stream.next())[0] == "cart"

    # All ten were released when the client went away, so three can open again at once.
    async def three_open() -> bool:
        async with (
            httpx.AsyncClient(base_url=base_url, timeout=10) as http,
            http.stream("GET", "/api/events", headers=bearer(token)) as a,
            http.stream("GET", "/api/events", headers=bearer(token)) as b,
            http.stream("GET", "/api/events", headers=bearer(token)) as c,
        ):
            return {a.status_code, b.status_code, c.status_code} == {200}

    assert await wait_until(three_open, within=3, interval=0.2)
    async with httpx.AsyncClient(base_url=base_url, headers=bearer(token)) as http:
        assert (await http.get("/api/health", params={"db": 1})).status_code == 200
        assert (await http.get("/api/v1/cart")).status_code == 200


async def test_revoked_token_or_logout_ends_the_stream(base_url: str) -> None:
    """Revoking the token or logging out ends the streams opened with it at once."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as browser:
        email = f"events-{secrets.token_hex(6)}@example.in"
        account = {"email": email, "password": "correct horse 1", "name": "A"}
        signed = await sign_up(browser, account)
        assert signed.status_code == 200, signed.text
        minted = await browser.post("/api/v1/tokens", json={"label": "stream"})
        assert minted.status_code == 200, minted.text
        token, token_id = minted.json()["token"], minted.json()["id"]

        async with (
            open_stream(base_url, token) as by_token,
            browser.stream("GET", "/api/events") as by_cookie_response,
        ):
            assert by_cookie_response.status_code == 200
            by_cookie = Stream(by_cookie_response)
            assert (await by_token.next())[0] == "cart"
            assert await by_cookie.next() == ("user", {"user_id": signed.json()["user_id"]})
            assert (await by_cookie.next())[0] == "cart"

            revoked = await browser.delete(
                f"/api/v1/tokens/{token_id}", headers={"X-Requested-With": "fetch"}
            )
            assert revoked.status_code == 200, revoked.text
            logged_out = await browser.post("/api/auth/logout", json={})
            assert logged_out.status_code == 200, logged_out.text

            ended = await asyncio.gather(by_token.ended(within=5), by_cookie.ended(within=5))
            assert ended == [True, True]
