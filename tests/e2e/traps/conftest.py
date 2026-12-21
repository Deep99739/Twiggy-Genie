"""Fixtures for the trap suite: `agent(**profile)` opens a fresh user's MCP session."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

import httpx
import pytest

from tests.e2e.conftest import McpFactory
from tests.e2e.traps.helpers import CITIES, Agent

OpenAgent = Callable[..., AbstractAsyncContextManager[Agent]]
Catalogue = dict[str, list[dict[str, Any]]]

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


async def _mint(base_url: str, profile: dict[str, Any]) -> dict[str, Any]:
    r = await post_token(base_url, profile)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def agent(base_url: str, mcp: McpFactory) -> OpenAgent:
    """`async with agent(diet="veg", city="Pune") as a:` a new user, one MCP session."""

    @asynccontextmanager
    async def _open(**profile: Any) -> AsyncIterator[Agent]:
        user = await _mint(base_url, profile)
        async with mcp(user["token"]) as client:
            yield Agent(client, user)

    return _open


# The catalogue never changes while a server runs, so scout it once per server and run.
_catalogues: dict[str, Catalogue] = {}
_catalogue_lock = asyncio.Lock()


@pytest.fixture
async def catalogue(base_url: str, agent: OpenAgent) -> Catalogue:
    """Every restaurant in every city, open or closed, as search lists it to a user who
    can eat anything. An allergic user's own search hides restaurants where nothing fits
    them (every Chinese restaurant for a soy allergy), so sweeps walk this list instead.
    """
    async with _catalogue_lock:
        if base_url not in _catalogues:

            async def scout(city: str) -> list[dict[str, Any]]:
                async with agent(diet="nonveg", allergens=[], city=city) as a:
                    found = await a.ok("search_restaurants", limit=20, include_closed=True)
                return found["restaurants"]

            found = await asyncio.gather(*(scout(c) for c in CITIES))
            # Dataset fact: 20 restaurants in each of the six cities.
            assert [len(f) for f in found] == [20] * len(CITIES), found
            _catalogues[base_url] = dict(zip(CITIES, found, strict=True))
    return _catalogues[base_url]
