"""Human confirmation inside third-party clients, end to end.

A client that declares form elicitation on MCP 2026-07-28 is asked, through the
multi-round-trip pattern, before place_order creates anything; the prompt comes only
after every confirmation check has passed, and no lock is held while it waits. A client
that does not declare it behaves exactly as before. preview_order carries an MCP Apps
widget, served as a `ui://` resource.
"""

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server.auth import AccessToken
from mcp.shared.exceptions import MCPError
from mcp_types import (
    CallToolResult,
    ElicitRequest,
    InputRequiredResult,
    InputResponses,
    TextResourceContents,
)
from mcp_types import ElicitResult as WireElicitResult
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import (
    McpFactory,
    MintToken,
    MintUser,
    call,
    local_only,
    post_token,
    remote,
    run_server,
)
from twiggy.core.constants import CONFIRMATION_TTL_SECONDS
from twiggy.db.models import AuditEvent
from twiggy.mcp import elicit as elicit_module
from twiggy.mcp import server as server_module
from twiggy.mcp.elicit import (
    CONFIRM_FIELD,
    STATE_TTL_SECONDS,
    open_state,
    request_state_key,
    seal_state,
)
from twiggy.mcp.server import ORDER_PREVIEW_URI
from twiggy.mcp.tools import TOOLS

VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
D0001 = "D0001"  # Mysore Masala Dosa at R001: ₹343, veg, no allergens

Reply = Callable[[str], Awaitable[ElicitResult[Any]]]
ElicitingFactory = Callable[
    [str, Reply, list[str]], AbstractAsyncContextManager[Client[StreamableHttpTransport]]
]


def answer(action: Literal["accept", "decline", "cancel"], confirm: bool = True) -> Reply:
    async def reply(_message: str) -> ElicitResult[Any]:
        if action != "accept":
            return ElicitResult(action=action)
        return ElicitResult(action="accept", content={CONFIRM_FIELD: confirm})

    return reply


@asynccontextmanager
async def _eliciting_client(
    base_url: str, token: str, reply: Reply, prompts: list[str]
) -> AsyncIterator[Client[StreamableHttpTransport]]:
    async def handler(message: str, *_: Any) -> ElicitResult[Any]:
        prompts.append(message)
        return await reply(message)

    transport = StreamableHttpTransport(f"{base_url}/mcp", auth=token)
    async with Client(transport, timeout=30, elicitation_handler=handler) as client:
        assert client.protocol_version == "2026-07-28"
        yield client


@pytest.fixture
def mcp_with_elicitation(base_url: str) -> ElicitingFactory:
    """`async with mcp_with_elicitation(token, reply, prompts) as c:` a client that
    declares elicitation, answers every prompt with `reply` and records each message."""

    def _connect(
        token: str, reply: Reply, prompts: list[str]
    ) -> AbstractAsyncContextManager[Client[StreamableHttpTransport]]:
        return _eliciting_client(base_url, token, reply, prompts)

    return _connect


async def _preview(c: Client[StreamableHttpTransport], dish_id: str = D0001) -> str:
    assert (await call(c, "add_to_cart", dish_id=dish_id))["ok"] is True
    preview = await call(c, "preview_order")
    assert preview["ok"] is True, preview
    return preview["confirmation_id"]


async def _orders(c: Client[StreamableHttpTransport]) -> list[dict[str, Any]]:
    return (await call(c, "list_orders"))["orders"]


# --- elicitation -----------------------------------------------------------------------------


async def test_place_order_elicits_when_the_client_supports_it(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken
):
    prompts: list[str] = []
    async with mcp_with_elicitation(await mint_token(**VEG), answer("accept"), prompts) as c:
        cid = await _preview(c)
        menu = await call(c, "get_menu", restaurant_id="R001")
        placed = await call(c, "place_order", confirmation_id=cid)
        assert placed["ok"] is True, placed
        assert placed["order"]["status"] == "PLACED"
        assert placed["order"]["bill"]["total"] == 343
        assert len(await _orders(c)) == 1
    assert len(prompts) == 1
    assert menu["restaurant"]["name"] in prompts[0]
    assert "₹343" in prompts[0]


@pytest.mark.parametrize("name", ["confirmationId", "confirmationID", "confirm_id"])
async def test_the_users_answer_counts_whatever_the_id_is_called(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken, name: str
):
    """The gate and the handler read the same id, so a no is a no and a yes is a yes."""
    prompts: list[str] = []
    async with mcp_with_elicitation(await mint_token(**VEG), answer("decline"), prompts) as c:
        refused = await call(c, "place_order", **{name: await _preview(c)})
        assert refused["error"]["code"] == "user_declined"
        assert await _orders(c) == []
    async with mcp_with_elicitation(await mint_token(**VEG), answer("accept"), prompts) as c:
        assert (await call(c, "place_order", **{name: await _preview(c)}))["ok"] is True
        assert len(await _orders(c)) == 1
    assert len(prompts) == 2


@pytest.mark.parametrize(
    "reply",
    [answer("decline"), answer("cancel"), answer("accept", confirm=False)],
    ids=["decline", "cancel", "accept-unticked"],
)
async def test_no_order_unless_the_user_says_yes(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken, reply: Reply
):
    prompts: list[str] = []
    token = await mint_token(**VEG)
    async with mcp_with_elicitation(token, reply, prompts) as c:
        cid = await _preview(c)
        refused = await call(c, "place_order", confirmation_id=cid)
        assert refused["ok"] is False
        assert refused["error"]["code"] == "user_declined"
        assert refused["error"]["severity"] == "requires_buyer_input"
        assert await _orders(c) == []
    assert len(prompts) == 1
    # Nothing was consumed: asked again and accepted, the same id still places.
    async with mcp_with_elicitation(token, answer("accept"), prompts) as c:
        placed = await call(c, "place_order", confirmation_id=cid)
        assert placed["ok"] is True, placed
        assert len(await _orders(c)) == 1
    assert len(prompts) == 2


async def test_clients_without_elicitation_behave_as_before(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        cid = await _preview(c)
        placed = await call(c, "place_order", confirmation_id=cid)
        assert placed["ok"] is True and placed["order"]["status"] == "PLACED"
        assert len(await _orders(c)) == 1


async def test_elicitation_does_not_replace_the_confirmation_id(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken
):
    prompts: list[str] = []
    async with mcp_with_elicitation(await mint_token(**VEG), answer("accept"), prompts) as c:
        made_up = await call(c, "place_order", confirmation_id="cnf_made_up")
        assert made_up["error"]["code"] == "confirmation_invalid"
        old = await _preview(c)
        await _preview(c)  # a newer preview supersedes the first id
        stale = await call(c, "place_order", confirmation_id=old)
        assert stale["error"]["code"] == "confirmation_superseded"
        assert await _orders(c) == []
    assert prompts == []


async def test_the_budget_challenge_still_comes_first(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken
):
    prompts: list[str] = []
    token = await mint_token(**VEG, budget=300)
    async with mcp_with_elicitation(token, answer("accept"), prompts) as c:
        cid = await _preview(c)
        challenge = await call(c, "place_order", confirmation_id=cid)
        assert challenge["error"]["code"] == "budget_ack_required"
        assert prompts == []
        placed = await call(c, "place_order", confirmation_id=cid, acknowledged_total=343)
        assert placed["ok"] is True, placed
        assert len(await _orders(c)) == 1
    assert len(prompts) == 1 and "₹343" in prompts[0]


async def test_no_lock_is_held_while_the_user_decides(
    mcp_with_elicitation: ElicitingFactory, mcp: McpFactory, mint_token: MintToken
):
    """The prompt waits outside any transaction: the same user's cart can change
    meanwhile, and the yes that follows is checked against the cart as it is then."""
    token = await mint_token(**VEG)
    prompts: list[str] = []
    async with mcp(token) as other:

        async def edit_then_accept(_message: str) -> ElicitResult[Any]:
            # Would block on the cart's row lock if placement still held it.
            changed = await asyncio.wait_for(call(other, "add_to_cart", dish_id=D0001), 10)
            assert changed["ok"] is True
            return ElicitResult(action="accept", content={CONFIRM_FIELD: True})

        async with mcp_with_elicitation(token, edit_then_accept, prompts) as c:
            cid = await _preview(c)
            stale = await call(c, "place_order", confirmation_id=cid)
            assert stale["error"]["code"] == "quote_stale"
            assert await _orders(c) == []
    assert len(prompts) == 1


@local_only
async def test_the_asking_call_is_audited_as_pending(
    mcp_with_elicitation: ElicitingFactory,
    mint_user: MintUser,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    user = await mint_user(**VEG)
    async with mcp_with_elicitation(user["token"], answer("decline"), []) as c:
        cid = await _preview(c)
        await call(c, "place_order", confirmation_id=cid)
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(AuditEvent)
            .where(AuditEvent.user_id == user["user_id"], AuditEvent.tool == "place_order")
            .order_by(AuditEvent.id)
        )
        seen = [(r.outcome, r.code) for r in rows]
    assert seen == [("blocked", "confirmation_pending"), ("blocked", "user_declined")]


# --- the sealed request state ------------------------------------------------------------------


def _ask(result: CallToolResult | InputRequiredResult) -> tuple[str, ElicitRequest]:
    assert isinstance(result, InputRequiredResult), result
    assert result.input_requests is not None and len(result.input_requests) == 1
    key, request = next(iter(result.input_requests.items()))
    assert isinstance(request, ElicitRequest)
    return key, request


async def test_state_sealed_for_one_user_is_refused_for_another(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken
):
    async with (
        mcp_with_elicitation(await mint_token(**VEG), answer("accept"), []) as a,
        mcp_with_elicitation(await mint_token(**VEG), answer("accept"), []) as b,
    ):
        cid_a, cid_b = await _preview(a), await _preview(b)
        first = await a.session.call_tool(
            "place_order", {"confirmation_id": cid_a}, allow_input_required=True
        )
        key, request = _ask(first)
        assert "₹343" in request.params.message
        assert isinstance(first, InputRequiredResult) and first.request_state is not None
        yes: InputResponses = {
            key: WireElicitResult(action="accept", content={CONFIRM_FIELD: True})
        }

        # B echoes A's sealed state and a yes, with A's id and then with its own.
        for args in ({"confirmation_id": cid_a}, {"confirmation_id": cid_b}):
            try:
                stolen = await b.session.call_tool(
                    "place_order",
                    args,
                    input_responses=yes,
                    request_state=first.request_state,
                    allow_input_required=True,
                )
            except MCPError:
                continue  # refused at the protocol layer
            if isinstance(stolen, CallToolResult):
                assert stolen.structured_content is not None
                assert stolen.structured_content["ok"] is False, stolen
        assert await _orders(b) == []
        assert await _orders(a) == []

        # A yes without the state the server sealed is not a yes: it asks again.
        _ask(
            await a.session.call_tool(
                "place_order",
                {"confirmation_id": cid_a},
                input_responses=yes,
                allow_input_required=True,
            )
        )
        assert await _orders(a) == []

        placed = await a.session.call_tool(
            "place_order",
            {"confirmation_id": cid_a},
            input_responses=yes,
            request_state=first.request_state,
            allow_input_required=True,
        )
        assert isinstance(placed, CallToolResult) and placed.structured_content is not None
        assert placed.structured_content["ok"] is True, placed
        assert len(await _orders(a)) == 1


async def test_replaying_an_accepted_state_after_placing_orders_nothing_more(
    mcp_with_elicitation: ElicitingFactory, mint_token: MintToken
):
    async with mcp_with_elicitation(await mint_token(**VEG), answer("accept"), []) as c:
        cid = await _preview(c)
        first = await c.session.call_tool(
            "place_order", {"confirmation_id": cid}, allow_input_required=True
        )
        key, _ = _ask(first)
        assert isinstance(first, InputRequiredResult) and first.request_state is not None
        yes: InputResponses = {
            key: WireElicitResult(action="accept", content={CONFIRM_FIELD: True})
        }
        results: list[dict[str, Any]] = []
        for _ in range(2):
            result = await c.session.call_tool(
                "place_order",
                {"confirmation_id": cid},
                input_responses=yes,
                request_state=first.request_state,
                allow_input_required=True,
            )
            assert isinstance(result, CallToolResult) and result.structured_content is not None
            results.append(result.structured_content)
        placed, replay = results
        assert placed["ok"] is True and not placed.get("already_placed"), placed
        assert replay["ok"] is True and replay["already_placed"] is True, replay
        assert replay["order"]["order_id"] == placed["order"]["order_id"]
        assert len(await _orders(c)) == 1


@pytest.fixture(scope="module")
def server_without_secret(
    sessionmaker: async_sessionmaker[AsyncSession], tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    """The app with INTERNAL_TOKEN_SECRET empty, on the seeded test database."""
    if remote():
        pytest.skip("BASE_URL is set: starts its own local server")
    with run_server(tmp_path_factory, INTERNAL_TOKEN_SECRET="") as url:
        yield url


async def test_without_the_secret_the_gate_is_off(server_without_secret: str):
    r = await post_token(server_without_secret, VEG)
    assert r.status_code == 200, r.text
    prompts: list[str] = []
    async with _eliciting_client(
        server_without_secret, r.json()["token"], answer("decline"), prompts
    ) as c:
        cid = await _preview(c)
        placed = await call(c, "place_order", confirmation_id=cid)
        assert placed["ok"] is True and placed["order"]["status"] == "PLACED", placed
        assert len(await _orders(c)) == 1
    assert prompts == []


SECRET = b"s" * 32
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def test_sealed_state_binds_the_user_the_id_and_a_short_expiry():
    assert STATE_TTL_SECONDS <= CONFIRMATION_TTL_SECONDS
    state = seal_state(SECRET, "usr_a", "cnf_1", NOW)
    assert open_state(SECRET, state, "usr_a", "cnf_1", NOW)
    assert open_state(SECRET, state, "usr_a", "cnf_1", NOW + timedelta(seconds=599))
    assert not open_state(SECRET, state, "usr_b", "cnf_1", NOW)
    assert not open_state(SECRET, state, "usr_a", "cnf_2", NOW)
    assert not open_state(SECRET, state, "usr_a", "cnf_1", NOW + timedelta(seconds=600))
    assert not open_state(b"t" * 32, state, "usr_a", "cnf_1", NOW)
    assert not open_state(
        SECRET, state[:-1] + ("0" if state[-1] != "0" else "1"), "usr_a", "cnf_1", NOW
    )
    assert not open_state(SECRET, "garbage", "usr_a", "cnf_1", NOW)
    assert state.startswith("elicit.v1|")


@pytest.mark.parametrize(
    "mac", ["é" * 64, "\ud800" * 64, "０" * 64], ids=["latin", "surrogate", "fullwidth"]
)
def test_a_non_ascii_mac_is_a_refusal_not_an_error(mac: str):
    expiry = seal_state(SECRET, "usr_a", "cnf_1", NOW).split("|")[1]
    assert not open_state(SECRET, f"elicit.v1|{expiry}|{mac}", "usr_a", "cnf_1", NOW)


def test_the_request_state_key_is_derived_not_random():
    assert request_state_key(SECRET) == request_state_key(SECRET)
    assert request_state_key(SECRET) != request_state_key(b"t" * 32)
    assert len(request_state_key(SECRET)) == 32
    assert request_state_key(SECRET) != SECRET


# --- place_order never raises out of the tool call -----------------------------------------------


def _boom(*_: Any, **__: Any) -> Any:
    raise RuntimeError("unexpected")


def _pending(details: dict[str, Any]) -> dict[str, Any]:
    error = {
        "code": "confirmation_pending",
        "message": "Waiting for the user.",
        "severity": "requires_buyer_input",
        "details": details,
    }
    return {"ok": False, "error": error, "messages": []}


GOOD = {"confirmation_id": "cnf_1", "restaurant": "R", "lines": [], "total": 1, "deliver_to": "H"}


@pytest.mark.parametrize(
    ("broken", "details"),
    [
        ("decide", GOOD),
        ("seal_state", GOOD),
        ("input_required", GOOD),
        (None, {k: v for k, v in GOOD.items() if k != "confirmation_id"}),
        (None, {**GOOD, "lines": [{"no_name": 1}]}),
    ],
    ids=["decide", "seal", "prompt", "no-id", "bad-lines"],
)
async def test_an_unexpected_failure_is_an_internal_error_not_an_exception(
    monkeypatch: pytest.MonkeyPatch, broken: str | None, details: dict[str, Any]
):
    """Every failure here is at least as strict as before: nothing is placed."""
    runtime = server_module._Runtime(None, lambda: NOW)  # pyright: ignore[reportPrivateUsage]
    runtime.elicit_secret = SECRET
    spec = next(t for t in TOOLS if t.name == "place_order")
    tool = server_module.RegistryTool.from_def(spec, runtime)
    calls: list[str] = []

    async def fake_call(self: Any, user_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(elicit_module.current_gate())
        return _pending(details)

    token = AccessToken(token="t", client_id="usr_a", scopes=[])
    monkeypatch.setattr(server_module, "get_access_token", lambda: token)
    monkeypatch.setattr(server_module, "get_context", lambda: object())
    monkeypatch.setattr(server_module.RegistryTool, "_call", fake_call)
    monkeypatch.setattr(elicit_module, "decide", lambda *_, **__: "ask")
    if broken is not None:
        monkeypatch.setattr(elicit_module, broken, _boom)

    result = await tool.run({"confirmation_id": "cnf_1"})

    assert result.is_error is True
    assert result.structured_content is not None
    assert result.structured_content["error"]["code"] == "internal_error"
    assert calls == ([] if broken == "decide" else ["ask"])


# --- the widget --------------------------------------------------------------------------------


async def test_preview_order_carries_the_order_widget(mcp: McpFactory, mint_token: MintToken):
    async with mcp(await mint_token(**VEG)) as c:
        tools = {t.name: t for t in await c.list_tools()}
        resources = {str(r.uri): r for r in await c.list_resources()}
        contents = await c.read_resource(ORDER_PREVIEW_URI)
    meta = tools["preview_order"].meta or {}
    assert meta["ui"]["resourceUri"] == ORDER_PREVIEW_URI
    assert "ui" not in (tools["place_order"].meta or {})
    assert resources[ORDER_PREVIEW_URI].mime_type == "text/html;profile=mcp-app"
    assert len(contents) == 1 and isinstance(contents[0], TextResourceContents)
    html = contents[0].text
    assert contents[0].mime_type == "text/html;profile=mcp-app"
    assert "Place order" in html and "place_order" in html and "tools/call" in html
    # Self-contained and safe with untrusted restaurant text.
    assert not re.search(r"https?://", html)
    for banned in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "<script src",
        "<link",
    ):
        assert banned not in html, banned
