"""Suggestions end to end: GET /api/v1/suggestions and the get_suggestions MCP tool.

These run against a server of their own with WEATHER_ENABLED=false, so the weather
lookup answers None without touching the network and suggestions come from the time of
day alone (the server's real clock, so any meal slot). That is also the path a slow or
down weather service takes.
"""

import json
import time
from collections.abc import Iterator
from typing import Any

import httpx
import jsonschema
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import post_token, remote, run_server

pytestmark = pytest.mark.skipif(remote(), reason="starts its own local server")

SLOTS = {"breakfast", "lunch", "snack", "dinner", "late_night"}
JAIN = {"diet": "jain", "city": "Bengaluru"}


@pytest.fixture(scope="module")
def server(
    sessionmaker: async_sessionmaker[AsyncSession], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    """The app with the weather lookup switched off, on the seeded test database."""
    with run_server(tmp_path_factory, WEATHER_ENABLED="false") as url:
        yield url


async def _token(base_url: str, **profile: Any) -> str:
    r = await post_token(base_url, profile)
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def _get_suggestions(base_url: str, token: str) -> httpx.Response:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        return await http.get("/api/v1/suggestions", headers={"authorization": f"Bearer {token}"})


def _dishes(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [d for s in body["suggestions"] for d in s["dishes"]]


async def test_a_jain_user_gets_only_jain_friendly_dishes(server: str):
    token = await _token(server, **JAIN)
    started = time.perf_counter()
    r = await _get_suggestions(server, token)
    elapsed = time.perf_counter() - started
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["context"]["meal_slot"] in SLOTS
    assert body["context"]["weather"] is None
    assert "weather_unavailable" in [m["code"] for m in body["messages"]]
    assert 1 <= len(body["suggestions"]) <= 3
    for s in body["suggestions"]:
        assert s["headline"] and s["reason"]
        assert 1 <= len(s["dishes"]) <= 3
    dishes = _dishes(body)
    assert dishes and all(d["jain_friendly"] and d["compatible"] for d in dishes)
    assert len({d["id"] for d in dishes}) == len(dishes)  # no dish suggested twice
    assert elapsed < 1.0  # Review Focus 2: time of day alone, well within a second


async def test_suggestions_need_a_login(server: str):
    async with httpx.AsyncClient(base_url=server, timeout=30) as http:
        r = await http.get("/api/v1/suggestions")
    assert r.status_code == 401
    assert r.json()["ok"] is False


async def test_the_tool_answers_the_same_shape_as_the_route(server: str):
    token = await _token(server, **JAIN)
    rest = (await _get_suggestions(server, token)).json()
    transport = StreamableHttpTransport(f"{server}/mcp", auth=token)
    async with Client(transport, timeout=30) as client:
        tools = {t.name: t for t in await client.list_tools()}
        tool = tools["get_suggestions"]
        assert len(tools) == 17
        assert tool.input_schema.get("properties", {}) == {}
        assert tool.annotations is not None
        assert tool.annotations.model_dump(exclude_none=True, by_alias=True) == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        }
        result = await client.call_tool_mcp("get_suggestions", {})
    body = result.structured_content
    assert result.is_error is False and body is not None and body["ok"] is True
    assert tool.output_schema is not None
    jsonschema.Draft202012Validator(tool.output_schema).validate(body)
    jsonschema.Draft202012Validator(tool.output_schema).validate(rest)
    assert set(body) == set(rest) == {"ok", "context", "suggestions", "messages"}
    assert body["context"] == rest["context"]
    assert all(d["jain_friendly"] for d in _dishes(body))
    # Each dish names its restaurant, and the advertised schema says it always will.
    assert all(
        isinstance(d["restaurant_name"], str) and d["restaurant_name"] for d in _dishes(body)
    )
    assert '"restaurant_name"' in json.dumps(tool.output_schema)
