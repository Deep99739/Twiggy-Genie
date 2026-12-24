"""/api/v1 end to end with bearer tokens: every route, the brief's flow and the status mapping."""

import asyncio
import secrets
from typing import Any

import httpx
import pytest

from tests.e2e.conftest import McpFactory, MintToken, call, sign_up

VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}

ROUTES = [
    ("GET", "/api/v1/restaurants"),
    ("GET", "/api/v1/restaurants/R001/menu"),
    ("GET", "/api/v1/cart"),
    ("DELETE", "/api/v1/cart"),
    ("POST", "/api/v1/cart/items"),
    ("PATCH", "/api/v1/cart/items/ln_x"),
    ("POST", "/api/v1/orders/preview"),
    ("POST", "/api/v1/orders"),
    ("GET", "/api/v1/orders"),
    ("GET", "/api/v1/orders/ord_x"),
    ("POST", "/api/v1/orders/ord_x/cancel"),
    ("GET", "/api/v1/profile"),
    ("PATCH", "/api/v1/profile"),
    ("GET", "/api/v1/addresses"),
    ("POST", "/api/v1/addresses"),
    ("PATCH", "/api/v1/addresses/adr_x"),
    ("GET", "/api/v1/tokens"),
    ("POST", "/api/v1/tokens"),
    ("DELETE", "/api/v1/tokens/tok_x"),
]


class Rest:
    """A tiny bearer-authenticated client for one user."""

    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self.http = http
        self.auth = {"authorization": f"Bearer {token}"}

    async def get(self, path: str, **params: Any) -> httpx.Response:
        return await self.http.get(path, params=params, headers=self.auth)

    async def post(self, path: str, body: Any = None) -> httpx.Response:
        return await self.http.post(path, json={} if body is None else body, headers=self.auth)

    async def patch(self, path: str, body: Any) -> httpx.Response:
        return await self.http.patch(path, json=body, headers=self.auth)

    async def delete(self, path: str) -> httpx.Response:
        return await self.http.delete(path, headers=self.auth)


async def _rest(base_url: str, token: str) -> tuple[httpx.AsyncClient, Rest]:
    http = httpx.AsyncClient(base_url=base_url, timeout=30)
    return http, Rest(http, token)


@pytest.mark.parametrize(("method", "path"), ROUTES)
@pytest.mark.parametrize("auth", [{}, {"authorization": "Bearer twg_" + "A" * 43}])
async def test_401_everywhere(base_url: str, method: str, path: str, auth: dict[str, str]):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.request(method, path, json={}, headers=auth)
    assert r.status_code == 401, r.text
    assert r.headers["www-authenticate"].startswith("Bearer")
    _assert_envelope_error(r, "unauthorized")


def _assert_envelope_error(r: httpx.Response, code: str) -> None:
    """Every /api/v1 failure has the tool envelope's shape, whatever step refused it."""
    body = r.json()
    assert set(body) == {"ok", "error", "messages"}, body
    assert body["ok"] is False and body["messages"] == []
    assert body["error"]["code"] == code and body["error"]["message"]
    assert body["error"]["severity"] == "recoverable"


async def test_415_is_an_envelope_too(base_url: str):
    """A cookie request that is not JSON is refused before any route runs; same shape."""
    unsafe = [(m, p) for m, p in ROUTES if m in ("POST", "PATCH", "DELETE")]
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        await _sign_up(http)
        for method, path in unsafe:
            r = await http.request(
                method, path, content=b"x=1", headers={"content-type": "text/plain"}
            )
            assert r.status_code == 415, (method, path, r.text)
            _assert_envelope_error(r, "unsupported_media_type")


async def _sign_up(http: httpx.AsyncClient) -> None:
    email = f"rest-{secrets.token_hex(6)}@example.in"
    r = await sign_up(http, {"email": email, "password": "longenough", "name": "A"})
    assert r.status_code == 200, r.text


async def test_token_route_errors_are_envelopes(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        await _sign_up(http)
        missing = await http.delete("/api/v1/tokens/tok_x", headers={"x-requested-with": "fetch"})
        assert missing.status_code == 404
        _assert_envelope_error(missing, "not_found")
        bad = await http.post("/api/v1/tokens", json=["not", "an", "object"])
        assert bad.status_code == 400
        _assert_envelope_error(bad, "invalid_input")


async def test_flow_over_rest(base_url: str, mint_token: MintToken):
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:
        found = await api.get("/api/v1/restaurants", query="dosa", veg_only="true", limit="5")
        assert found.status_code == 200, found.text
        body = found.json()
        assert body["ok"] is True and 1 <= len(body["restaurants"]) <= 5

        menu = await api.get("/api/v1/restaurants/r001/menu", max_price="400")
        assert menu.status_code == 200
        assert all(d["price"] <= 400 for d in menu.json()["dishes"])

        added = await api.post("/api/v1/cart/items", {"dish_id": "D0001"})
        assert added.status_code == 200 and added.json()["cart"]["bill"]["total"] == 343
        line_id = added.json()["cart"]["lines"][0]["line_id"]
        patched = await api.patch(f"/api/v1/cart/items/{line_id}", {"quantity": 2})
        assert patched.status_code == 200 and patched.json()["cart"]["bill"]["total"] == 686
        viewed = await api.get("/api/v1/cart")
        assert viewed.json()["cart"]["lines"][0]["quantity"] == 2

        preview = await api.post("/api/v1/orders/preview")
        assert preview.status_code == 200, preview.text
        confirmation = preview.json()["confirmation_id"]
        placed = await api.post("/api/v1/orders", {"confirmation_id": confirmation})
        assert placed.status_code == 200, placed.text
        order_id = placed.json()["order"]["order_id"]
        assert placed.json()["order"]["status"] == "PLACED"

        listed = await api.get("/api/v1/orders", limit="3")
        assert [o["order_id"] for o in listed.json()["orders"]] == [order_id]
        tracked = await api.get(f"/api/v1/orders/{order_id}")
        assert tracked.status_code == 200 and tracked.json()["order"]["order_id"] == order_id

        cancelled = await api.post(f"/api/v1/orders/{order_id}/cancel")
        assert cancelled.status_code == 200 and cancelled.json()["order"]["status"] == "CANCELLED"
        again = await api.post(f"/api/v1/orders/{order_id}/cancel")
        assert again.status_code in (200, 409)

        assert (await api.get("/api/v1/cart")).json()["cart"]["lines"] == []
        profile = await api.get("/api/v1/profile")
        assert profile.json()["profile"]["diet"] == "veg"


async def test_status_mapping(base_url: str, mint_token: MintToken):
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:

        async def post(path: str, body: Any = None) -> httpx.Response:
            return await api.post(path, body)

        async def get(path: str, **params: Any) -> httpx.Response:
            return await api.get(path, **params)

        assert (await post("/api/v1/orders", {"confirmation_id": "cnf_x"})).status_code == 409
        assert (await get("/api/v1/restaurants/R999/menu")).status_code == 404
        lots = await post("/api/v1/cart/items", {"dish_id": "D0001", "quantity": "lots"})
        assert lots.status_code == 400

        # Every body is the envelope.
        for r in (lots, await get("/api/v1/restaurants/R999/menu")):
            body = r.json()
            assert body["ok"] is False and set(body) == {"ok", "error", "messages"}
            assert {"code", "message", "severity"} <= set(body["error"])

        assert (await get("/api/v1/restaurants", limit="lots")).status_code == 400
        assert (await post("/api/v1/orders/preview")).json()["error"]["code"] == "cart_empty"
        assert (await post("/api/v1/orders/preview")).status_code == 409
        assert (await get("/api/v1/orders/ord_nope")).status_code == 404
        assert (await post("/api/v1/orders/ord_nope/cancel")).status_code == 404
        assert (await api.patch("/api/v1/cart/items/ln_nope", {"quantity": 1})).status_code == 404
        no_qty = await api.patch("/api/v1/cart/items/ln_nope", {})
        assert no_qty.status_code == 400
        too_many = await post("/api/v1/cart/items", {"dish_id": "D0001", "quantity": 99})
        assert too_many.status_code == 409
        assert too_many.json()["error"]["code"] == "quantity_out_of_range"

        await post("/api/v1/cart/items", {"dish_id": "D0001"})
        missing_address = await post("/api/v1/orders/preview", {"address_id": "adr_nope"})
        assert missing_address.status_code == 404
        assert missing_address.json()["error"]["code"] == "address_not_found"

        bad_json = await http.post(
            "/api/v1/cart/items",
            content=b"{not json",
            headers={**api.auth, "content-type": "application/json"},
        )
        assert bad_json.status_code == 400 and bad_json.json()["ok"] is False
        assert (await post("/api/v1/cart/items", [1, 2])).status_code == 400


async def test_a_diet_conflict_is_409(base_url: str, mint_token: MintToken):
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:
        menu = (await api.get("/api/v1/restaurants/R001/menu")).json()["dishes"]
        clash = next((d for d in menu if not d["compatible"]), None)
        if clash is None:
            pytest.skip("R001 has no dish that conflicts with this profile")
        r = await api.post("/api/v1/cart/items", {"dish_id": clash["id"]})
    assert r.status_code == 409
    assert r.json()["error"]["code"] in {"diet_conflict", "allergen_conflict"}


async def test_rest_and_mcp_share_one_cart(base_url: str, mcp: McpFactory, mint_token: MintToken):
    token = await mint_token(**VEG)
    http, api = await _rest(base_url, token)
    async with http, mcp(token) as client:
        await api.post("/api/v1/cart/items", {"dish_id": "D0001"})
        seen = await call(client, "view_cart")
        assert [line["dish_id"] for line in seen["cart"]["lines"]] == ["D0001"]

        await call(client, "add_to_cart", dish_id="D0001")
        assert (await api.get("/api/v1/cart")).json()["cart"]["lines"][0]["quantity"] == 2

        # Preview over MCP, place over REST, track over MCP: one order history.
        preview = await call(client, "preview_order")
        placed = await api.post("/api/v1/orders", {"confirmation_id": preview["confirmation_id"]})
        assert placed.status_code == 200, placed.text
        order_id = placed.json()["order"]["order_id"]
        tracked = await call(client, "track_order")
        assert tracked["order"]["order_id"] == order_id
        listed = await call(client, "list_orders")
        assert [o["order_id"] for o in listed["orders"]] == [order_id]
        # Placing the same confirmation over MCP is the same order, not a second one.
        replay = await call(client, "place_order", confirmation_id=preview["confirmation_id"])
        assert replay["order"]["order_id"] == order_id and replay["already_placed"] is True


async def test_users_are_isolated_over_rest(base_url: str, mint_token: MintToken):
    http, asha = await _rest(base_url, await mint_token(**VEG))
    async with http:
        ravi = Rest(http, await mint_token(**VEG))
        await asha.post("/api/v1/cart/items", {"dish_id": "D0001"})
        preview = (await asha.post("/api/v1/orders/preview")).json()
        order = (
            await asha.post("/api/v1/orders", {"confirmation_id": preview["confirmation_id"]})
        ).json()["order"]
        assert (await ravi.get("/api/v1/cart")).json()["cart"]["lines"] == []
        assert (await ravi.get(f"/api/v1/orders/{order['order_id']}")).status_code == 404
        assert (await ravi.post(f"/api/v1/orders/{order['order_id']}/cancel")).status_code == 404
        assert (await ravi.get("/api/v1/orders")).json()["orders"] == []


# --- addresses under concurrency ----------------------------------------------------------------

RACE_ROUNDS = 8


async def test_an_address_move_racing_a_preview_never_misdelivers(
    base_url: str, mint_token: MintToken
):
    """A preview and a city change fired together: the order is placed exactly as
    previewed (same address, same line and city) or refused; never sent somewhere else."""
    http, api = await _rest(base_url, await mint_token(**VEG))
    outcomes: list[str] = []
    async with http:
        for n in range(RACE_ROUNDS):
            cart = (await api.get("/api/v1/cart")).json()["cart"]
            if not cart["lines"]:
                added = await api.post("/api/v1/cart/items", {"dish_id": "D0001"})
                assert added.status_code == 200, added.text
            city = "Pune" if n % 2 == 0 else "Bengaluru"
            previewed, moved = await asyncio.gather(
                api.post("/api/v1/orders/preview"), api.patch("/api/v1/profile", {"city": city})
            )
            assert moved.status_code == 200, moved.text
            preview = previewed.json()
            if previewed.status_code != 200:  # the move came first: too far for this restaurant
                assert preview["error"]["code"] == "out_of_delivery_area", previewed.text
                outcomes.append("too_far")
                continue
            placed = await api.post(
                "/api/v1/orders", {"confirmation_id": preview["confirmation_id"]}
            )
            if placed.status_code == 200:
                order = placed.json()["order"]
                assert order["deliver_to"] == preview["order_preview"]["deliver_to"], (n, order)
                outcomes.append("placed")
            else:
                assert placed.status_code == 409, placed.text
                code = placed.json()["error"]["code"]
                assert code in {"quote_stale", "confirmation_superseded"}, placed.text
                outcomes.append(code)
        profile = (await api.get("/api/v1/profile")).json()["profile"]
    assert profile["default_address"]["city"] == profile["city"], profile
    assert len(outcomes) == RACE_ROUNDS


async def test_parallel_default_changes_never_fail(base_url: str, mint_token: MintToken):
    """Many make-default calls at once, by PATCH and by POST: every one succeeds and the
    user ends with exactly one default address."""
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:
        for n in range(3):
            r = await api.post(
                "/api/v1/addresses", {"label": f"A{n}", "line": f"Road {n}", "city": "Bengaluru"}
            )
            assert r.status_code == 200, r.text
        ids = [a["address_id"] for a in (await api.get("/api/v1/addresses")).json()["addresses"]]
        calls = [
            api.patch(f"/api/v1/addresses/{ids[i % len(ids)]}", {"make_default": True})
            for i in range(16)
        ]
        calls += [
            api.post(
                "/api/v1/addresses",
                {"label": f"N{n}", "line": f"Lane {n}", "city": "Bengaluru", "make_default": True},
            )
            for n in range(4)
        ]
        answers = await asyncio.gather(*calls)
        assert [r.status_code for r in answers] == [200] * len(calls), [
            r.text for r in answers if r.status_code != 200
        ]
        listed = (await api.get("/api/v1/addresses")).json()["addresses"]
        default = (await api.get("/api/v1/profile")).json()["profile"]["default_address"]
    assert default is not None and default == listed[0]
    assert default["address_id"] in {r.json()["address"]["address_id"] for r in answers}
    assert len(listed) == len(ids) + 4


@pytest.mark.parametrize(
    "body",
    [
        {"make_default": True, "label": "Office"},
        {"make_default": True, "city": "Pune"},
        {"label": "Office"},
        {},
    ],
)
async def test_address_patch_takes_only_make_default(
    base_url: str, mint_token: MintToken, body: dict[str, Any]
):
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:
        added = await api.post(
            "/api/v1/addresses", {"label": "Flat", "line": "FC Road", "city": "Bengaluru"}
        )
        flat = added.json()["address"]
        r = await api.patch(f"/api/v1/addresses/{flat['address_id']}", body)
        assert r.status_code == 400, r.text
        _assert_envelope_error(r, "invalid_input")
        default = (await api.get("/api/v1/profile")).json()["profile"]["default_address"]
        assert default["address_id"] != flat["address_id"]  # nothing was applied
        ok = await api.patch(f"/api/v1/addresses/{flat['address_id']}", {"make_default": True})
        assert ok.status_code == 200 and ok.json()["address"] == flat


async def _order_dosa(api: Rest) -> str:
    assert (await api.post("/api/v1/cart/items", {"dish_id": "D0001"})).status_code == 200
    preview = (await api.post("/api/v1/orders/preview")).json()
    placed = await api.post("/api/v1/orders", {"confirmation_id": preview["confirmation_id"]})
    assert placed.status_code == 200, placed.text
    return placed.json()["order"]["order_id"]


async def test_memory_can_be_turned_off_with_a_bearer_token(base_url: str, mint_token: MintToken):
    """Memory is not a spending control, so a bearer token may switch it."""
    http, api = await _rest(base_url, await mint_token(**VEG))
    async with http:
        assert (await api.get("/api/v1/profile")).json()["profile"]["memory_enabled"] is True
        await _order_dosa(api)
        latest = await _order_dosa(api)
        usual = (await api.get("/api/v1/orders")).json()["usual"]
        assert usual["order_id"] == latest and usual["times_ordered"] == 2
        assert usual["restaurant_name"] == "Chaat Hub 1" and usual["total_now"] == 343
        narrowed = (await api.get("/api/v1/orders", restaurant="pizza")).json()
        assert narrowed["orders"] == [] and narrowed.get("usual") is None

        off = await api.patch("/api/v1/profile", {"memory_enabled": False})
        assert off.status_code == 200, off.text
        assert off.json()["profile"]["memory_enabled"] is False
        assert off.json()["profile"]["diet"] == "veg"  # nothing else changed
        listed = (await api.get("/api/v1/orders")).json()
        assert listed.get("usual") is None and len(listed["orders"]) == 2

        bad = await api.patch("/api/v1/profile", {"memory_enabled": "nope"})
        assert bad.status_code == 400
        _assert_envelope_error(bad, "invalid_input")
        on = await api.patch("/api/v1/profile", {"memory_enabled": True})
        assert on.json()["profile"]["memory_enabled"] is True
        assert (await api.get("/api/v1/orders")).json()["usual"]["order_id"] == latest


async def test_memory_switch_with_the_session_cookie(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        await _sign_up(http)
        r = await http.patch("/api/v1/profile", json={"memory_enabled": False})
        assert r.status_code == 200, r.text
        assert r.json()["profile"]["memory_enabled"] is False
        assert (await http.get("/api/v1/profile")).json()["profile"]["memory_enabled"] is False
