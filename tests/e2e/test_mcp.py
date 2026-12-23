"""/mcp end to end: a real server, real Postgres and the official MCP client. No mocks."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from typing import Any

import httpx
import jsonschema
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp_types import CallToolResult, TextContent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import (
    McpFactory,
    MintInternal,
    MintToken,
    MintUser,
    call,
    call_result,
    local_only,
    post_token,
    remote,
    run_server,
    wait_until,
)
from twiggy.db.models import AuditEvent
from twiggy.mcp.server import MCP_MAX_BODY_BYTES
from twiggy.mcp.tools import TOOLS, TOOLS_BY_NAME

RPC = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HDR = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
EXPECTED_TOOLS = [t.name for t in TOOLS]

TOKEN_HELP = "Missing or invalid bearer token. Get one from POST /api/eval/token."


async def _post(base_url: str, headers: dict[str, str], body: Any = RPC) -> httpx.Response:
    async with httpx.AsyncClient(timeout=30) as http:
        return await http.post(
            f"{base_url}/mcp", headers={**HDR, **headers}, json=body, follow_redirects=False
        )


# --- transport and authentication ----------------------------------------------------------


@pytest.mark.parametrize(
    "auth",
    [
        {},
        {"authorization": "Bearer twg_wrong"},
        {"authorization": "Basic abc"},
        {"authorization": "Bearer"},
        {"authorization": "bearer twg_" + "A" * 43},  # well-formed, never issued
    ],
)
async def test_401_without_a_valid_token(base_url: str, auth: dict[str, str]):
    r = await _post(base_url, auth)
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Bearer")


async def test_mcp_path_does_not_redirect(base_url: str, mint_token: MintToken):
    r = await _post(base_url, {"authorization": f"Bearer {await mint_token()}"})
    assert r.status_code == 200, r.text
    assert len(_rpc_result(r)["tools"]) == len(EXPECTED_TOOLS)


async def test_wire_format(base_url: str, mint_token: MintToken):
    """What any client sees on the wire, whatever its SDK: the spec's camelCase fields."""
    auth = {"authorization": f"Bearer {await mint_token(**VEG)}"}
    listed = _rpc_result(await _post(base_url, auth))["tools"]
    add = next(t for t in listed if t["name"] == "add_to_cart")
    assert {"name", "title", "description", "inputSchema", "outputSchema", "annotations"} <= set(
        add
    )
    assert add["annotations"]["readOnlyHint"] is False

    def tools_call(rpc_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        params = {"name": name, "arguments": arguments}
        return {"jsonrpc": "2.0", "id": rpc_id, "method": "tools/call", "params": params}

    good = _rpc_result(await _post(base_url, auth, tools_call(2, "view_cart", {})))
    assert good["isError"] is False and good["structuredContent"]["ok"] is True
    assert json.loads(good["content"][0]["text"]) == good["structuredContent"]
    bad = _rpc_result(
        await _post(base_url, auth, tools_call(3, "place_order", {"confirmation_id": "cnf_x"}))
    )
    assert bad["isError"] is True
    assert bad["structuredContent"]["error"]["code"] == "confirmation_invalid"
    assert json.loads(bad["content"][0]["text"]) == bad["structuredContent"]


async def test_the_rest_of_the_app_is_unchanged(base_url: str):
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.get(f"{base_url}/api/health")
        missing = await http.get(f"{base_url}/no-such-page")
    assert r.json() == {"ok": True}
    assert missing.status_code == 404


async def test_cors_preflight_for_the_browser_inspector(base_url: str):
    wanted = [
        "authorization",
        "content-type",
        "accept",
        "mcp-protocol-version",
        "mcp-session-id",
        "mcp-method",
        "mcp-name",
    ]
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.options(
            f"{base_url}/mcp",
            headers={
                "origin": "http://localhost:6274",
                "access-control-request-method": "POST",
                "access-control-request-headers": ", ".join(wanted),
            },
        )
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == "*"
    allowed = {h.strip().lower() for h in r.headers["access-control-allow-headers"].split(",")}
    assert set(wanted) <= allowed
    methods = {m.strip() for m in r.headers["access-control-allow-methods"].split(",")}
    assert {"GET", "POST", "DELETE", "OPTIONS"} <= methods
    assert "access-control-allow-credentials" not in r.headers


async def test_cors_headers_on_answers_and_on_401(base_url: str, mint_token: MintToken):
    origin = {"origin": "http://localhost:6274"}
    ok = await _post(base_url, {**origin, "authorization": f"Bearer {await mint_token()}"})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "*"
    assert "mcp-session-id" in ok.headers["access-control-expose-headers"].lower()
    denied = await _post(base_url, origin)
    assert denied.status_code == 401
    assert denied.headers["access-control-allow-origin"] == "*"


# --- limits -------------------------------------------------------------------------------

E2E_RATE_LIMIT = 5


@pytest.fixture(scope="module")
def limited_server(
    sessionmaker: async_sessionmaker[AsyncSession], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    """A second local server whose /mcp allows only E2E_RATE_LIMIT requests per token."""
    if remote():
        pytest.skip("BASE_URL is set: the remote server's rate limit is not configurable")
    with run_server(tmp_path_factory, MCP_RATE_PER_MINUTE=str(E2E_RATE_LIMIT)) as url:
        yield url


@local_only
async def test_each_user_is_rate_limited(limited_server: str, mint_internal: MintInternal):
    """Over the per-user limit: 429 with Retry-After, whichever of the user's tokens is
    used; another user is unaffected."""
    user = (await post_token(limited_server, VEG)).json()
    second = (await post_token(limited_server, VEG)).json()["token"]
    now = datetime.now(UTC)
    # The same user's eval token and two internal tokens (as Genie mints per turn).
    same_user = [user["token"], mint_internal(user["user_id"], now)]
    same_user.append(mint_internal(user["user_id"], now + timedelta(seconds=1)))
    if time.time() % 60 > 50:  # the limit counts real one-minute windows
        await asyncio.sleep(60 - time.time() % 60 + 0.5)
    answers = [
        await _post(limited_server, {"authorization": f"Bearer {same_user[i % 3]}"})
        for i in range(E2E_RATE_LIMIT + 2)
    ]
    assert [r.status_code for r in answers] == [200] * E2E_RATE_LIMIT + [429, 429]
    refused = answers[-1]
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert refused.json()["error"] == "rate_limited"
    assert "register" not in refused.text.lower()
    # The official client sees the refusal as an error, not as a tool result.
    transport = StreamableHttpTransport(f"{limited_server}/mcp", auth=same_user[2])
    with pytest.raises(Exception):  # noqa: B017 - the client's own error type for an HTTP 429
        async with Client(transport, timeout=30) as client:
            await client.list_tools()
    other = await _post(limited_server, {"authorization": f"Bearer {second}"})
    assert other.status_code == 200


async def test_request_bodies_are_capped(base_url: str, mint_token: MintToken):
    """A body over MCP_MAX_BODY_BYTES is refused with 413, declared or streamed."""
    bearer = {**HDR, "authorization": f"Bearer {await mint_token()}"}
    pad = "x" * MCP_MAX_BODY_BYTES
    big = json.dumps({**RPC, "params": {"pad": pad}}).encode()

    async def chunks() -> AsyncIterator[bytes]:
        for start in range(0, len(big), 64 * 1024):
            yield big[start : start + 64 * 1024]

    async with httpx.AsyncClient(timeout=30) as http:
        declared = await http.post(f"{base_url}/mcp", headers=bearer, content=big)
        streamed = await http.post(f"{base_url}/mcp", headers=bearer, content=chunks())
        normal = await http.post(f"{base_url}/mcp", headers=bearer, json=RPC)
    for r in (declared, streamed):
        assert r.status_code == 413, r.text
        assert r.json()["error"] == "request_too_large"
    assert normal.status_code == 200


async def test_internal_tokens(
    base_url: str, mint_user: MintUser, mint_internal: MintInternal, mcp: McpFactory
):
    user = await mint_user(**VEG)
    now = datetime.now(UTC)
    good = mint_internal(user["user_id"], now)
    async with mcp(good) as c:
        assert (await call(c, "get_profile"))["profile"]["diet"] == "veg"

    expired = mint_internal(user["user_id"], now - timedelta(minutes=10))
    forged = good[:-4] + ("0000" if not good.endswith("0000") else "1111")
    other_user = good.replace(user["user_id"], "usr_" + "0" * 24, 1)  # signature no longer fits
    ghost = mint_internal("usr_" + "0" * 24, now)  # correctly signed, but nobody is behind it
    for token in (expired, forged, other_user, ghost):
        r = await _post(base_url, {"authorization": f"Bearer {token}"})
        assert r.status_code == 401, token
        assert r.headers["www-authenticate"].startswith("Bearer")


async def test_401_explains_itself_plainly(base_url: str):
    invalid = await _post(base_url, {"authorization": "Bearer twg_wrong"})
    challenge = invalid.headers["www-authenticate"]
    assert challenge.startswith("Bearer ") and 'error="invalid_token"' in challenge
    assert TOKEN_HELP in challenge
    assert invalid.json()["error_description"] == TOKEN_HELP
    missing = await _post(base_url, {})
    assert missing.headers["www-authenticate"].startswith("Bearer")
    assert "error=" not in missing.headers["www-authenticate"]  # RFC 6750: no error when absent
    for r in (invalid, missing):
        assert "register" not in r.text.lower() + r.headers["www-authenticate"].lower()


async def test_other_methods_and_paths(base_url: str, mint_token: MintToken):
    """Pinned: what /mcp does with requests that are not plain authorised POSTs."""
    bearer = {"authorization": f"Bearer {await mint_token()}"}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as http:
        assert (await http.delete(f"{base_url}/mcp")).status_code == 401
        assert (await http.get(f"{base_url}/mcp")).status_code == 401
        # Authorised, but stateless: no GET stream to open.
        assert (await http.get(f"{base_url}/mcp", headers=bearer)).status_code == 405
        slash = await http.post(f"{base_url}/mcp/", headers=HDR, json=RPC)
        assert slash.status_code == 307
        assert slash.headers["location"] == f"{base_url}/mcp"
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as http:
        followed = await http.post(f"{base_url}/mcp/", headers=HDR, json=RPC)
    assert followed.status_code == 401 and followed.url.path == "/mcp"


async def test_server_identifies_as_twiggy(base_url: str, mcp: McpFactory, mint_token: MintToken):
    """Our name and version, never the framework's, on modern and legacy handshakes."""
    expected = {"name": "Twiggy", "version": version("twiggy")}
    token = await mint_token()
    async with mcp(token) as c:
        info = c.server_info
        assert info is not None
        assert {"name": info.name, "version": info.version} == expected
        result = await call_result(c, "view_cart")
    meta_info = (result.meta or {}).get("io.modelcontextprotocol/serverInfo")
    assert meta_info is None or meta_info == expected

    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "e2e", "version": "0"},
        },
    }
    r = await _post(base_url, {"authorization": f"Bearer {token}"}, initialize)
    assert _rpc_result(r)["serverInfo"] == expected


# --- the tool list -------------------------------------------------------------------------


async def test_lists_seventeen_typed_tools(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token()) as c:
        tools = await c.list_tools()
        names = {t.name for t in tools}
        assert {"get_suggestions", "reorder", "lock_group_order"} <= names and len(tools) == 17
        add = next(t for t in tools if t.name == "add_to_cart")
        assert "dish_id" in add.input_schema["properties"]
        assert add.output_schema is not None and add.output_schema["type"] == "object"
        assert add.annotations is not None


async def test_every_tool_matches_the_registry(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token()) as c:
        tools = await c.list_tools()
    assert [t.name for t in tools] == EXPECTED_TOOLS
    for t in tools:
        spec = TOOLS_BY_NAME[t.name]
        assert t.title == spec.title
        assert t.description == spec.description
        assert t.annotations is not None
        assert t.annotations.model_dump(exclude_none=True, by_alias=True) == spec.annotations
        # The input model's fields are the top-level arguments, not wrapped in an object.
        assert t.input_schema["type"] == "object"
        assert set(t.input_schema.get("properties", {})) == set(spec.input.model_fields)
        required = {n for n, f in spec.input.model_fields.items() if f.is_required()}
        assert set(t.input_schema.get("required", [])) == required
        assert t.output_schema is not None and t.output_schema["type"] == "object"
        assert {"ok", "error", "messages"} <= set(t.output_schema["properties"])
        assert set(t.output_schema["properties"]) == set(spec.output.model_fields)
        assert "anyOf" not in t.output_schema and "oneOf" not in t.output_schema


# --- calling tools -------------------------------------------------------------------------


async def test_the_briefs_flow(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        assert len((await call(c, "get_menu", restaurant_id="R001"))["dishes"]) == 25
        assert (await call(c, "add_to_cart", dish_id="D0001"))["cart"]["bill"]["total"] == 343
        p = await call(c, "preview_order")
        placed = await call(c, "place_order", confirmation_id=p["confirmation_id"])
        assert placed["order"]["status"] == "PLACED"
        order_id = placed["order"]["order_id"]
        assert (await call(c, "track_order"))["order"]["order_id"] == order_id
        cancelled = await call(c, "cancel_order", order_id=order_id)
        assert cancelled["order"]["status"] == "CANCELLED"


async def test_results_fit_the_advertised_schemas(mcp: McpFactory, mint_token: MintToken):
    """What a strict client (the Inspector, say) checks: every result, success or failure,
    validates against the outputSchema that tools/list advertised."""
    async with mcp(await mint_token(**VEG)) as c:
        schemas = {t.name: t.output_schema for t in await c.list_tools()}
        results = [
            ("search_restaurants", await call(c, "search_restaurants", query="dosa")),
            ("get_menu", await call(c, "get_menu", restaurant_id="R001")),
            ("add_to_cart", await call(c, "add_to_cart", dish_id="D0001")),
            ("view_cart", await call(c, "view_cart")),
            ("get_profile", await call(c, "get_profile")),
            ("preview_order", preview := await call(c, "preview_order")),
            ("place_order", await call(c, "place_order", confirmation_id="cnf_nope")),
            (
                "place_order",
                await call(c, "place_order", confirmation_id=preview["confirmation_id"]),
            ),
            ("track_order", await call(c, "track_order")),
            ("list_orders", await call(c, "list_orders")),
            ("update_cart_item", await call(c, "update_cart_item", dish_id="D0001")),
            ("clear_cart", await call(c, "clear_cart")),
        ]
    assert len(results[1][1]["dishes"]) == 25
    for name, body in results:
        schema = schemas[name]
        assert schema is not None
        jsonschema.Draft202012Validator(schema).validate(body)


async def test_results_are_structured_and_json_text(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        result = await call_result(c, "view_cart")
    assert result.is_error is False
    assert result.structured_content is not None and result.structured_content["ok"] is True
    assert len(result.content) == 1
    assert json.loads(_text(result)) == result.structured_content


async def test_sloppy_arguments_reach_our_validation(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        out = await call(c, "add_to_cart", dish_id=" d0001 ", quantity="2", note="extra key")
        assert out["ok"] is True, out
        assert [(ln["dish_id"], ln["quantity"]) for ln in out["cart"]["lines"]] == [("D0001", 2)]
        assert (await call(c, "get_menu", restaurant_id="r001", veg_only="true"))["ok"] is True


async def test_invalid_input_is_a_tool_error(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        result = await call_result(c, "add_to_cart", quantity="lots")
    assert result.is_error is True
    assert result.structured_content is not None
    assert result.structured_content["error"]["code"] == "invalid_input"
    fields = {e["field"] for e in result.structured_content["error"]["details"]["errors"]}
    assert fields == {"dish_id", "quantity"}


async def test_business_failures_are_tool_errors(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        tools = {t.name: t for t in await c.list_tools()}
        result = await call_result(c, "place_order", confirmation_id="cnf_made_up")
    assert result.is_error is True
    body = result.structured_content
    assert body is not None
    assert body["ok"] is False and body["error"]["code"] == "confirmation_invalid"
    assert json.loads(_text(result)) == body
    # The failure envelope fits the advertised output schema too.
    jsonschema.validate(body, tools["place_order"].output_schema or {})


async def test_a_diet_conflict_is_a_tool_error(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        menu = await call(c, "get_menu", restaurant_id="R001")
        blocked = next(d for d in menu["dishes"] if not d["compatible"])
        result = await call_result(c, "add_to_cart", dish_id=blocked["id"])
    assert result.is_error is True
    assert result.structured_content is not None
    code = result.structured_content["error"]["code"]
    assert code in {"diet_conflict", "allergen_conflict"}
    assert code == blocked["blocked_reasons"][0]["code"]


async def test_unknown_tool_is_a_tool_error(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token()) as c:
        result = await call_result(c, "drop_tables")
    # FastMCP answers this itself, before any tool runs: a tool error, not a protocol error.
    assert result.is_error is True
    assert "drop_tables" in _text(result)


async def test_two_tokens_are_isolated(mcp: McpFactory, mint_token: MintToken):
    token_a, token_b = await mint_token(**VEG), await mint_token(**VEG)
    async with mcp(token_a) as a, mcp(token_b) as b:
        assert (await call(a, "add_to_cart", dish_id="D0001"))["cart"]["item_count"] == 1
        assert (await call(b, "view_cart"))["cart"]["item_count"] == 0

        preview = await call(a, "preview_order")
        stolen = await call_result(b, "place_order", confirmation_id=preview["confirmation_id"])
        assert stolen.is_error is True
        assert stolen.structured_content is not None
        assert stolen.structured_content["error"]["code"] == "confirmation_invalid"

        placed = await call(a, "place_order", confirmation_id=preview["confirmation_id"])
        order_id = placed["order"]["order_id"]
        for name in ("track_order", "cancel_order"):
            other = await call_result(b, name, order_id=order_id)
            assert other.is_error is True, name
            assert other.structured_content is not None
            assert other.structured_content["error"]["code"] == "not_found"
        assert (await call(b, "list_orders"))["orders"] == []
        assert (await call(a, "track_order"))["order"]["status"] == "PLACED"


async def test_a_user_id_argument_is_ignored(mcp: McpFactory, mint_user: MintUser):
    a, b = await mint_user(**VEG), await mint_user(**VEG)
    async with mcp(a["token"]) as c:
        await call(c, "add_to_cart", dish_id="D0001", user_id=b["user_id"])
    async with mcp(b["token"]) as c:
        assert (await call(c, "view_cart"))["cart"]["item_count"] == 0


async def test_reaches_delivered(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        await call(c, "add_to_cart", dish_id="D0001")
        p = await call(c, "preview_order")
        order_id = (await call(c, "place_order", confirmation_id=p["confirmation_id"]))["order"][
            "order_id"
        ]
        seen: list[str] = []

        async def delivered() -> bool:
            order = (await call(c, "track_order", order_id=order_id))["order"]
            if not seen or seen[-1] != order["status"]:
                seen.append(order["status"])
            return order["status"] == "DELIVERED"

        assert await wait_until(delivered, within=45), seen
    assert seen[0] == "PLACED" and seen[-1] == "DELIVERED"


def _text(result: CallToolResult) -> str:
    """The text of a result's first content block, which must be text."""
    block = result.content[0]
    assert isinstance(block, TextContent), block
    return block.text


def _rpc_result(r: httpx.Response) -> dict[str, Any]:
    """The JSON-RPC result from a JSON or a single-event SSE answer."""
    if r.headers["content-type"].startswith("text/event-stream"):
        data = [ln[5:].strip() for ln in r.text.splitlines() if ln.startswith("data:")]
        return json.loads(data[-1])["result"]
    return r.json()["result"]


@local_only
async def test_only_genies_calls_carry_a_trace(
    base_url: str,
    mint_internal: MintInternal,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    """A reply's reference is kept with its tool calls; a stranger cannot write one."""
    user = (await post_token(base_url, VEG)).json()
    trace = {"x-twiggy-trace": "tw_0123456789"}
    genie = mint_internal(user["user_id"], datetime.now(UTC))
    for token, headers in (
        (genie, trace),
        (genie, {"x-twiggy-trace": "tw_<script>"}),
        (user["token"], trace),
    ):
        transport = StreamableHttpTransport(f"{base_url}/mcp", auth=token, headers=headers)
        async with Client(transport, timeout=30) as client:
            await client.call_tool("view_cart", {})
    async with sessionmaker() as s:
        rows = await s.scalars(select(AuditEvent).order_by(AuditEvent.at, AuditEvent.id))
        assert [row.detail.get("trace") for row in rows] == ["tw_0123456789", None, None]
