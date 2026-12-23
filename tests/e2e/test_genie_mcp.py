"""Genie's loopback MCP client against the real server: what the model can and cannot reach.

The live server checks internal tokens against its own wall clock, so these tests mint them
with the real time, not the frozen `clock` fixture (whose instant has long passed).
"""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from mcp.shared.exceptions import MCPError
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import EvalUser
from twiggy.db.models import ChatTurn
from twiggy.db.models import Profile as ProfileRow
from twiggy.genie import agent as agent_module
from twiggy.genie import turns
from twiggy.genie.agent import run_turn
from twiggy.genie.mcp_client import MODEL_HIDDEN_TOOLS, connect_twiggy
from twiggy.genie.models import MockStep, MockToolCall, mock_model

pytestmark = pytest.mark.usefixtures("genie_loopback")

ALL_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "update_cart_item",
    "clear_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
    "list_orders",
    "get_profile",
    "get_suggestions",
    "reorder",
    "start_group_order",
    "get_group_order",
    "lock_group_order",
}


def wall_clock() -> datetime:
    return datetime.now(UTC)


async def play(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: str,
    message: str,
    *,
    model: Model | None = None,
    intent_model: Model | None = None,
) -> list[dict[str, Any]]:
    """One whole turn in this process, begun and run as the route does; its events."""
    async with sessionmaker() as session:
        begun = await turns.begin(
            session, user_id=user_id, chat_id="chat_test", message=message, message_id=None
        )
    events = run_turn(
        user_id=user_id,
        chat_id=begun.chat_id,
        turn_id=begun.turn_id,
        trace_id=begun.trace_id,
        message=message,
        now=wall_clock,
        model=model,
        intent_model=intent_model,
        sessionmaker=sessionmaker,
    )
    return [event async for event in events]


async def last_turn(sessionmaker: async_sessionmaker[AsyncSession], user_id: str) -> ChatTurn:
    async with sessionmaker() as session:
        turn = await session.scalar(
            select(ChatTurn).where(ChatTurn.user_id == user_id).order_by(desc(ChatTurn.created_at))
        )
    assert turn is not None
    return turn


async def test_model_toolset_cannot_order(eval_user: EvalUser):
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        assert "place_order" not in tw.tool_names and "cancel_order" not in tw.tool_names
        assert {"search_restaurants", "add_to_cart", "preview_order"} <= set(tw.tool_names)
        assert (await tw.call("get_menu", restaurant_id="R001"))["ok"]


async def test_tool_names_are_every_server_tool_but_the_hidden_two(eval_user: EvalUser):
    assert frozenset({"place_order", "cancel_order"}) == MODEL_HIDDEN_TOOLS
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        assert set(tw.tool_names) == ALL_TOOLS - MODEL_HIDDEN_TOOLS
        assert len(tw.tool_names) == len(set(tw.tool_names))


async def test_the_model_is_never_offered_the_hidden_tools(eval_user: EvalUser):
    """What the model actually receives, read from inside a real agent run."""
    offered: list[set[str]] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        offered.append({tool.name for tool in info.function_tools})
        return ModelResponse(parts=[TextPart("ok")])

    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        agent = Agent(FunctionModel(model), toolsets=[tw.toolset])
        await agent.run("hello")
        assert offered == [set(tw.tool_names)]
        assert not offered[0] & MODEL_HIDDEN_TOOLS


async def test_a_model_that_tries_to_place_an_order_cannot(
    eval_user: EvalUser, allow_mock_models: None
):
    """Even a model that names place_order with a valid confirmation id orders nothing."""
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        assert (await tw.call("add_to_cart", dish_id="D0001"))["ok"]
        preview = await tw.call("preview_order")
        confirmation_id = preview["confirmation_id"]

        agent = Agent(
            mock_model(
                [
                    MockStep(
                        tool_calls=[
                            MockToolCall(
                                name="place_order", args={"confirmation_id": confirmation_id}
                            )
                        ]
                    ),
                    MockStep(text="I could not place it."),
                ]
            ),
            toolsets=[tw.toolset],
        )
        result = await agent.run("order it now")
        assert result.output == "I could not place it."
        orders = await tw.call("list_orders")
        assert orders["ok"] and orders["orders"] == []


async def test_the_model_can_use_the_visible_tools(eval_user: EvalUser, allow_mock_models: None):
    seen: list[Any] = []
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        agent = Agent(
            mock_model(
                [
                    MockStep(
                        tool_calls=[MockToolCall(name="add_to_cart", args={"dish_id": "D0001"})]
                    ),
                    MockStep(tool_calls=[MockToolCall(name="preview_order")]),
                    MockStep(text="Here is your preview."),
                ]
            ),
            toolsets=[tw.toolset],
        )
        result = await agent.run("one masala dosa please")
        for message in result.all_messages():
            for part in message.parts:
                if isinstance(part, ToolCallPart):
                    seen.append(part.tool_name)
        assert seen == ["add_to_cart", "preview_order"]
        cart = await tw.call("view_cart")
        assert cart["cart"]["item_count"] == 1 and cart["cart"]["bill"]["total"] == 343


async def test_call_reaches_hidden_tools_and_returns_failed_envelopes(eval_user: EvalUser):
    """`tw.call` is the server-side path: it can reach place_order, and returns errors."""
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        envelope = await tw.call("place_order", confirmation_id="cnf_" + "0" * 32)
        assert envelope["ok"] is False
        assert envelope["error"]["code"] == "confirmation_invalid"


async def test_each_user_sees_only_their_own_cart(
    eval_user: EvalUser, make_eval_user: Callable[..., Any]
):
    other: EvalUser = await make_eval_user()
    async with connect_twiggy(eval_user.user_id, wall_clock) as tw:
        assert (await tw.call("add_to_cart", dish_id="D0001"))["ok"]
    async with connect_twiggy(other.user_id, wall_clock) as tw:
        assert (await tw.call("view_cart"))["cart"]["item_count"] == 0


async def test_an_unknown_user_cannot_connect():
    with pytest.raises(MCPError):  # the server's 401, as the MCP client reports it
        async with connect_twiggy("usr_" + "0" * 24, wall_clock) as tw:
            await tw.call("view_cart")


# --- the usual, as the model sees it ---------------------------------------------------------

ORDER_INTENT = {
    "kind": "order",
    "has_target": True,
    "has_constraints": False,
    "refers_to_previous": False,
}
REORDER_INTENT = {
    "kind": "reorder",
    "has_target": False,
    "has_constraints": False,
    "refers_to_previous": True,
}


async def _order_dosa_twice(user_id: str) -> str:
    async with connect_twiggy(user_id, wall_clock) as tw:
        order_id = ""
        for _ in range(2):
            assert (await tw.call("add_to_cart", dish_id="D0001"))["ok"]
            preview = await tw.call("preview_order")
            placed = await tw.call("place_order", confirmation_id=preview["confirmation_id"])
            assert placed["ok"], placed
            order_id = placed["order"]["order_id"]
        return order_id


async def _usual_in_prompt(user_id: str, sessionmaker: Any) -> Any:
    """Play one turn in this process with a model that records its instructions; the
    `usual` from the prompt's state block."""
    seen: list[str | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append(info.instructions)
        yield "ok"

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(info.instructions)
        return ModelResponse(parts=[TextPart("ok")])

    intent = mock_model([MockStep(text=json.dumps(REORDER_INTENT))])
    model = FunctionModel(respond, stream_function=stream)
    events = await play(sessionmaker, user_id, "my usual", model=model, intent_model=intent)
    assert not [e for e in events if e["type"] == "error"], events
    assert seen and seen[0] is not None
    match = re.search(r"<state>\n(.*)\n</state>", seen[0], re.S)
    assert match, seen[0]
    return json.loads(match.group(1))["usual"]


async def test_the_prompt_carries_the_usual_and_drops_it_with_memory_off(
    eval_user: EvalUser, allow_mock_models: None, sessionmaker: Any
):
    latest = await _order_dosa_twice(eval_user.user_id)
    usual = await _usual_in_prompt(eval_user.user_id, sessionmaker)
    assert usual["order_id"] == latest and usual["times_ordered"] == 2
    assert usual["lines"] == [{"dish_id": "D0001", "name": "Mysore Masala Dosa", "quantity": 1}]

    async with sessionmaker() as s:
        await s.execute(
            update(ProfileRow)
            .where(ProfileRow.user_id == eval_user.user_id)
            .values(memory_enabled=False)
        )
        await s.commit()
    assert await _usual_in_prompt(eval_user.user_id, sessionmaker) is None


# --- the turn deadline -----------------------------------------------------------------------


async def test_a_stalled_model_ends_at_the_deadline_with_a_generic_error_and_is_saved(
    eval_user: EvalUser,
    allow_mock_models: None,
    sessionmaker: Any,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(agent_module, "TURN_DEADLINE_SECONDS", 1.0)

    async def stalls(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(60)
        yield "too late"  # pragma: no cover

    def never(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("streamed only")  # pragma: no cover

    intent = mock_model([MockStep(text=json.dumps(ORDER_INTENT))])
    started = time.monotonic()
    model = FunctionModel(never, stream_function=stalls)
    events = await play(
        sessionmaker, eval_user.user_id, "a masala dosa please", model=model, intent_model=intent
    )
    assert time.monotonic() - started < 15
    assert [e["type"] for e in events][-3:] == ["error", "usage", "done"]
    saved = await last_turn(sessionmaker, eval_user.user_id)
    assert events[-3]["message"] == f"{agent_module.GENERIC_ERROR} Reference: {saved.trace_id}"
    assert saved.status == "failed" and saved.trace is not None
    assert saved.trace["failure"] == "deadline"
    assert saved.user_text == "a masala dosa please"
    assert any(p.get("type") == "error" for p in saved.parts)
