"""The turn deadline around an order, and what a turn leaves behind when it does not end well.

The turn runs in this process, with its limits shortened, and calls the real server's /mcp.
A test holds an order up by locking the user's cart row, which placing an order needs.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import httpx2
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import EvalUser, local_only, wait_until
from tests.e2e.test_chat import ORDER, SMALLTALK
from tests.e2e.test_genie_mcp import last_turn, play, wall_clock
from twiggy.db.models import Cart, ChatTurn, Order
from twiggy.genie import agent as agent_module
from twiggy.genie import turns
from twiggy.genie.intent import Intent
from twiggy.genie.mcp_client import TwiggyConnection, connect_twiggy
from twiggy.genie.models import MockStep, MockToolCall, mock_model
from twiggy.genie.tracing import Trace, TraceFilter

pytestmark = [local_only, pytest.mark.usefixtures("genie_loopback", "allow_mock_models")]

Maker = async_sessionmaker[AsyncSession]
Events = list[dict[str, Any]]


def of(events: Events, kind: str) -> Events:
    return [e for e in events if e["type"] == kind]


def intends(intent: dict[str, Any]) -> Any:
    return mock_model([MockStep(text=Intent.model_validate(intent).model_dump_json())])


async def say(sessionmaker: Maker, user_id: str, text: str, *steps: MockStep) -> Events:
    return await play(
        sessionmaker,
        user_id,
        text,
        model=mock_model(list(steps)),
        intent_model=intends(ORDER if len(steps) > 1 else SMALLTALK),
    )


async def previewed(sessionmaker: Maker, user_id: str) -> None:
    add = MockToolCall(name="add_to_cart", args={"dish_id": "D0001"})
    preview = MockToolCall(name="preview_order", args={})
    events = await say(
        sessionmaker,
        user_id,
        "one masala dosa",
        MockStep(tool_calls=[add]),
        MockStep(tool_calls=[preview]),
        MockStep(text="Here is your order."),
    )
    assert of(events, "preview"), events


async def orders(sessionmaker: Maker, user_id: str) -> list[str]:
    async with sessionmaker() as s:
        return list((await s.scalars(select(Order.id).where(Order.user_id == user_id))).all())


@asynccontextmanager
async def held(sessionmaker: Maker, row: Any, seconds: float) -> AsyncIterator[None]:
    """The rows `row` selects, locked for the first `seconds` of the block."""

    async def hold() -> None:
        async with sessionmaker() as s:
            assert (await s.scalars(row.with_for_update())).all()
            locked.set()
            await asyncio.sleep(seconds)

    locked = asyncio.Event()
    holding = asyncio.create_task(hold())
    await locked.wait()
    yield
    await holding


async def test_a_slow_placement_outlives_the_deadline(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    user_id = eval_user.user_id
    await previewed(sessionmaker, user_id)
    monkeypatch.setattr(agent_module, "TURN_DEADLINE_SECONDS", 2.0)
    started = time.monotonic()
    async with held(sessionmaker, select(Cart).where(Cart.user_id == user_id), 4):
        events = await say(sessionmaker, user_id, "yes")
    assert time.monotonic() - started > 3.5  # it did outlast the deadline
    assert of(events, "error") == []
    (order_id,) = await orders(sessionmaker, user_id)
    assert of(events, "order")[0]["order"]["order_id"] == order_id
    assert "Order placed" in str(of(events, "text"))
    saved = await last_turn(sessionmaker, user_id)
    assert saved.status == "done" and of(saved.parts, "order")


async def test_a_deadline_before_the_placement_prevents_it(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    user_id = eval_user.user_id
    await previewed(sessionmaker, user_id)
    monkeypatch.setattr(agent_module, "TURN_DEADLINE_SECONDS", 1.5)
    real = turns.note_placement

    async def slow_note(*args: Any) -> bool:
        kept = await real(*args)
        time.sleep(1.6)  # noqa: ASYNC251 - the deadline goes by with no await to notice it
        return kept

    monkeypatch.setattr(turns, "note_placement", slow_note)
    events = await say(sessionmaker, user_id, "yes")
    assert of(events, "tool_start") == []
    assert "Try again" in of(events, "error")[0]["message"]
    assert await orders(sessionmaker, user_id) == []
    saved = await last_turn(sessionmaker, user_id)
    assert saved.status == "failed" and saved.trace is not None
    assert saved.trace["failure"] == "deadline"
    assert turns.unanswered_placement(saved.parts) is None


async def test_a_placement_with_no_answer_is_looked_up(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    """The order went through, but its answer was lost on the way back."""
    user_id = eval_user.user_id
    await previewed(sessionmaker, user_id)
    real = TwiggyConnection.call

    async def answer_lost(self: TwiggyConnection, name: str, /, **args: Any) -> dict[str, Any]:
        result = await real(self, name, **args)
        if name == "place_order":
            raise ConnectionError("lost")
        return result

    monkeypatch.setattr(TwiggyConnection, "call", answer_lost)
    events = await say(sessionmaker, user_id, "yes")
    (order_id,) = await orders(sessionmaker, user_id)
    assert of(events, "order")[0]["order"]["order_id"] == order_id
    assert of(events, "error") == [] and of(events, "notice") == []


async def test_an_unknown_outcome_is_told_as_unknown(
    eval_user: EvalUser,
    sessionmaker: Maker,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
):
    user_id = eval_user.user_id
    await previewed(sessionmaker, user_id)
    monkeypatch.setattr(agent_module, "PLACEMENT_SECONDS", 1.0)
    async with held(sessionmaker, select(Cart).where(Cart.user_id == user_id), 3):
        events = await say(sessionmaker, user_id, "yes")
    saved = await last_turn(sessionmaker, user_id)
    (notice,) = of(events, "notice")
    assert notice["code"] == "outcome_unknown"
    assert "Check your orders" in notice["content"] and str(saved.trace_id) in notice["content"]
    # Never the generic "try again": the order may exist.
    assert of(events, "error") == [] and of(events, "order") == []
    assert saved.status == "failed"

    # Whichever way it went in the end, the chat and the orders agree.
    async def agree() -> bool:
        async with httpx2.AsyncClient(base_url=base_url) as http:
            auth = {"authorization": f"Bearer {eval_user.token}"}
            parts = (await http.get("/api/chat", headers=auth)).json()["turns"][-1]["parts"]
        shown = [p["order"]["order_id"] for p in of(parts, "order")]
        return shown == await orders(sessionmaker, user_id)

    await asyncio.sleep(2)
    assert await wait_until(agree, within=5)


async def test_a_turn_marked_interrupted_places_nothing(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    """A server that stalled past its lease, then carried on: the user has been told the reply
    was cut off, so their yes is no longer acted on."""
    user_id = eval_user.user_id
    await previewed(sessionmaker, user_id)
    real = turns.note_placement

    async def too_late(session: AsyncSession, turn_id: str, start: dict[str, Any]) -> bool:
        await session.execute(
            update(ChatTurn).where(ChatTurn.id == turn_id).values(status="interrupted")
        )
        await session.commit()
        return await real(session, turn_id, start)

    monkeypatch.setattr(turns, "note_placement", too_late)
    events = await say(sessionmaker, user_id, "yes")
    assert of(events, "tool_start") == [] and of(events, "error")
    assert await orders(sessionmaker, user_id) == []
    assert (await last_turn(sessionmaker, user_id)).status == "interrupted"


async def test_a_turn_that_is_no_longer_ours_stops(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    """Its chat was deleted while it ran, say."""
    monkeypatch.setattr(turns, "RENEW_SECONDS", 0.3)
    user_id = eval_user.user_id
    playing = asyncio.create_task(
        say(sessionmaker, user_id, "thanks a lot", MockStep(text="Hi", pause_seconds=60))
    )
    await asyncio.sleep(0.6)
    async with sessionmaker() as s:
        await s.execute(update(ChatTurn).values(status="interrupted"))
        await s.commit()
    events = await asyncio.wait_for(playing, timeout=10)
    assert of(events, "error")
    saved = await last_turn(sessionmaker, user_id)
    assert saved.status == "interrupted" and saved.trace is not None
    assert saved.trace["failure"] == "ended_elsewhere"


async def test_a_running_turn_keeps_its_lease(
    eval_user: EvalUser, sessionmaker: Maker, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(turns, "RENEW_SECONDS", 0.3)
    monkeypatch.setattr(turns, "LEASE_SECONDS", 1.0)
    user_id = eval_user.user_id
    playing = asyncio.create_task(
        say(sessionmaker, user_id, "thanks a lot", MockStep(text="Hi", pause_seconds=2.5))
    )
    for _ in range(4):
        await asyncio.sleep(0.6)
        async with sessionmaker() as s:
            await turns.interrupt_dead(s, user_id)
    assert of(await playing, "error") == []
    assert (await last_turn(sessionmaker, user_id)).status == "done"


async def test_a_stopping_server_marks_what_it_cuts_off(eval_user: EvalUser, sessionmaker: Maker):
    user_id = eval_user.user_id
    playing = asyncio.create_task(
        say(sessionmaker, user_id, "thanks a lot", MockStep(text="Hi there", pause_seconds=60))
    )
    await asyncio.sleep(1)
    await agent_module.finish_running(0.1)
    events = await asyncio.wait_for(playing, timeout=5)
    assert events[-1] == {"type": "done"}
    assert of(events, "notice")[0]["code"] == "interrupted" and of(events, "error") == []
    saved = await last_turn(sessionmaker, user_id)
    assert saved.status == "interrupted" and of(saved.parts, "text") == []
    assert saved.trace is not None and saved.trace["failure"] == "server_stopped"


# --- the trace -------------------------------------------------------------------------------


@pytest.fixture
def sent_traces(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The X-Twiggy-Trace header of every request this process sends."""
    seen: list[str | None] = []
    real = httpx2.AsyncHTTPTransport.handle_async_request

    async def record(self: Any, request: Any) -> Any:
        seen.append(request.headers.get("x-twiggy-trace"))
        return await real(self, request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", record)
    return seen


async def test_every_call_to_the_server_names_the_turn(
    eval_user: EvalUser, sent_traces: list[str | None]
):
    trace = Trace("tw_0123456789")
    async with connect_twiggy(eval_user.user_id, wall_clock, trace) as tw:
        assert (await tw.call("view_cart"))["ok"]
        assert not (await tw.call("track_order", order_id="nope"))["ok"]
    assert sent_traces and set(sent_traces) == {"tw_0123456789"}
    assert [(c["name"], c["code"]) for c in trace.tool_calls] == [
        ("view_cart", "ok"),
        ("track_order", "not_found"),
    ]


@pytest.fixture
def tagged_lines() -> Iterator[list[str]]:
    lines: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(self.format(record))

    handler = Keep()
    handler.addFilter(TraceFilter())
    handler.setFormatter(logging.Formatter("%(name)s%(trace)s: %(message)s"))
    agent_logger = logging.getLogger("twiggy.genie.agent")
    level = agent_logger.level
    agent_logger.addHandler(handler)
    agent_logger.setLevel(logging.INFO)
    yield lines
    agent_logger.removeHandler(handler)
    agent_logger.setLevel(level)


async def test_a_turns_log_lines_carry_its_reference(
    eval_user: EvalUser, sessionmaker: Maker, tagged_lines: list[str]
):
    await say(sessionmaker, eval_user.user_id, "thanks a lot", MockStep(text="Hi"))
    trace_id = (await last_turn(sessionmaker, eval_user.user_id)).trace_id
    assert tagged_lines
    assert all(line.startswith(f"twiggy.genie.agent [{trace_id}]: ") for line in tagged_lines)
