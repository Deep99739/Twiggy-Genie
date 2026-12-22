"""GET /api/eval/audit: what the eval runner reads to count what the server blocked.

Every event here is made by a real call over /mcp; nothing is written to the database
directly.
"""

import httpx

from tests.e2e.conftest import McpFactory, MintToken, call
from tests.e2e.traps.helpers import dataset_dishes

URL = "/api/eval/audit"


def _peanut_dish_at(restaurant_id: str) -> str:
    return next(
        d["id"]
        for d in dataset_dishes().values()
        if d["restaurant_id"] == restaurant_id
        and "peanut" in d["allergens"]
        and d["veg_type"] == "veg"
    )


async def _audit(base_url: str, token: str) -> httpx.Response:
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        return await http.get(URL, headers={"authorization": f"Bearer {token}"})


async def test_audit_lists_own_calls_in_order(
    base_url: str, mint_token: MintToken, mcp: McpFactory
):
    token = await mint_token(diet="veg", allergens=["peanut"], city="Bengaluru")
    peanut = _peanut_dish_at("R001")
    async with mcp(token) as client:
        assert (await call(client, "add_to_cart", dish_id="D0001"))["ok"] is True
        assert (await call(client, "add_to_cart", dish_id=peanut))["ok"] is False
        assert (await call(client, "place_order", confirmation_id="x"))["ok"] is False

    r = await _audit(base_url, token)
    assert r.status_code == 200
    events = r.json()["events"]
    assert [(e["tool"], e["outcome"], e["code"]) for e in events] == [
        ("add_to_cart", "ok", None),
        ("add_to_cart", "blocked", "allergen_conflict"),
        ("place_order", "blocked", "confirmation_invalid"),
    ]
    assert all(set(e) == {"at", "tool", "outcome", "code", "detail"} for e in events)
    assert events[1]["detail"]["args"]["dish_id"] == peanut
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
    # Reading the log is not itself a tool call.
    assert (await _audit(base_url, token)).json()["events"] == events


async def test_audit_is_private(base_url: str, mint_token: MintToken, mcp: McpFactory):
    busy, quiet = await mint_token(), await mint_token()
    async with mcp(busy) as client:
        await call(client, "view_cart")
    assert len((await _audit(base_url, busy)).json()["events"]) == 1
    assert (await _audit(base_url, quiet)).json() == {"events": []}


async def test_audit_requires_auth(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        assert (await http.get(URL)).status_code == 401
    assert (await _audit(base_url, "twg_" + "x" * 43)).status_code == 401
