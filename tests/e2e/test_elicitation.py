"""Human confirmation inside third-party clients, end to end.

A client that declares form elicitation on MCP 2026-07-28 is asked, through the
multi-round-trip pattern, before place_order creates anything; the prompt comes only
after every confirmation check has passed, and no lock is held while it waits. A client
that does not declare it behaves exactly as before. preview_order carries an MCP Apps
widget, served as a `ui://` resource.
"""

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StreamableHttpTransport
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

from tests.e2e.conftest import McpFactory, MintToken, MintUser, call, local_only
from twiggy.core.constants import CONFIRMATION_TTL_SECONDS
from twiggy.db.models import AuditEvent
from twiggy.mcp.elicit import (
    CONFIRM_FIELD,
    STATE_TTL_SECONDS,
    open_state,
    request_state_key,
    seal_state,
)
from twiggy.mcp.server import ORDER_PREVIEW_URI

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


@pytest.fixture
def mcp_with_elicitation(base_url: str) -> ElicitingFactory:
    """`async with mcp_with_elicitation(token, reply, prompts) as c:` a client that
    declares elicitation, answers every prompt with `reply` and records each message."""

    @asynccontextmanager
    async def _connect(
        token: str, reply: Reply, prompts: list[str]
    ) -> AsyncIterator[Client[StreamableHttpTransport]]:
        async def handler(message: str, *_: Any) -> ElicitResult[Any]:
            prompts.append(message)
            return await reply(message)

        transport = StreamableHttpTransport(f"{base_url}/mcp", auth=token)
        async with Client(transport, timeout=30, elicitation_handler=handler) as client:
            assert client.protocol_version == "2026-07-28"
            yield client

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


def test_the_request_state_key_is_derived_not_random():
    assert request_state_key(SECRET) == request_state_key(SECRET)
    assert request_state_key(SECRET) != request_state_key(b"t" * 32)
    assert len(request_state_key(SECRET)) == 32
    assert request_state_key(SECRET) != SECRET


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
