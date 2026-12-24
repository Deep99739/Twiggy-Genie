"""A Genie turn's model plumbing: tool calls run one at a time, never in parallel, and
`usage` names the model that served.

A model may answer with several tool calls in one step (add two dishes, then preview).
Run together, they race on the same cart. The turn runs them in the order the model
emitted them, each starting only once the one before it has finished.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import CommittedPreview
from twiggy.core.live import Subscription
from twiggy.genie.agent import (  # pyright: ignore[reportPrivateUsage]
    _agent,
    _Previous,
    _Turn,
    already_placed_on_no,
    language_hint,
)
from twiggy.genie.intent import FALLBACK_INTENT
from twiggy.genie.toolset import GenieTools

CALLS = [("add_to_cart", {"dish_id": "D0001"}), ("add_to_cart", {"dish_id": "D0002"})]


def two_calls_at_once() -> FunctionModel:
    """Step 1: two tool calls in one response. Step 2: text."""

    def step(messages: list[ModelMessage]) -> int:
        return sum(isinstance(m, ModelResponse) for m in messages) + 1

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if step(messages) == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(name, args, tool_call_id=f"c{i}")
                    for i, (name, args) in enumerate(CALLS)
                ]
            )
        return ModelResponse(parts=[TextPart("Both added.")])

    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if step(messages) == 1:
            yield {
                i: DeltaToolCall(
                    name=name, json_args=f'{{"dish_id": "{args["dish_id"]}"}}', tool_call_id=f"c{i}"
                )
                for i, (name, args) in enumerate(CALLS)
            }
        else:
            yield "Both added."

    return FunctionModel(respond, stream_function=stream, model_name="two-at-once")


class Recorder:
    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []

    async def call(self, name: str, /, **args: Any) -> dict[str, Any]:
        dish = str(args["dish_id"])
        self.log.append(("start", dish))
        await asyncio.sleep(0.05)  # long enough for a parallel call to start meanwhile
        self.log.append(("end", dish))
        return {"ok": True, "cart": {"item_count": 1}}


def definitions(recorder: Recorder) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()

    @toolset.tool_plain
    async def add_to_cart(dish_id: str) -> dict[str, Any]:  # pyright: ignore[reportUnusedFunction]
        return await recorder.call("add_to_cart", dish_id=dish_id)

    return toolset


async def run(toolset: AbstractToolset[Any], *, streamed: bool) -> None:
    if streamed:
        async with _agent.run_stream_events(
            "add both", model=two_calls_at_once(), toolsets=[toolset]
        ) as events:
            async for _ in events:
                pass
    else:
        await _agent.run("add both", model=two_calls_at_once(), toolsets=[toolset])


SEQUENTIAL = [("start", "D0001"), ("end", "D0001"), ("start", "D0002"), ("end", "D0002")]


async def test_without_the_switch_the_two_calls_overlap():
    """The control: pydantic-ai runs one step's tool calls in parallel by default."""
    recorder = Recorder()
    await run(definitions(recorder), streamed=True)
    assert recorder.log[:2] == [("start", "D0001"), ("start", "D0002")]


async def test_the_turns_toolset_runs_tool_calls_one_at_a_time():
    for streamed in (True, False):
        recorder = Recorder()
        tools = GenieTools(definitions(Recorder()), call=recorder.call)
        await run(tools, streamed=streamed)
        assert recorder.log == SEQUENTIAL, streamed


async def test_every_tool_the_model_sees_is_marked_sequential():
    tools = GenieTools(definitions(Recorder()), call=Recorder().call)
    seen: dict[str, bool] = {}

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.update({t.name: t.sequential for t in info.function_tools})
        return ModelResponse(parts=[TextPart("ok")])

    await Agent(FunctionModel(respond)).run("hi", toolsets=[tools])
    assert seen == {"add_to_cart": True}


def test_usage_names_the_model_that_served_the_last_call():
    turn = _Turn(
        chat_id="chat_1",
        user_id="usr_1",
        message="hi",
        now=lambda: datetime.now(UTC),
        model=None,
        intent_model=None,
        sessionmaker=cast(Any, None),
        turn_id="turn_1",
        trace_id="tw_0123456789",
    )
    assert turn.usage_event()["model"] is None  # no model ran (a typed yes, say)
    turn.use_model(FunctionModel(lambda m, i: ModelResponse(parts=[]), model_name="intent"))
    assert turn.serving_model == "intent"
    turn.served.append("gemini-3.1-flash-lite")  # a fallback chain notes who answered
    assert turn.serving_model == "gemini-3.1-flash-lite"
    # A model that is not a chain notes nothing: its own name, not the intent model's.
    turn.use_model(FunctionModel(lambda m, i: ModelResponse(parts=[]), model_name="genie"))
    assert turn.serving_model == "genie"
    turn.served.append("openai/gpt-oss-120b")
    assert turn.usage_event()["model"] == "openai/gpt-oss-120b"


# --- a "no" to a preview that was already placed ---------------------------------------------


@pytest.mark.parametrize(
    ("order", "says", "never"),
    [
        ({"status": "PLACED", "cancellable": True}, "You can still cancel it", None),
        ({"status": "PREPARING", "cancellable": True}, "You can still cancel it", None),
        ({"status": "OUT_FOR_DELIVERY", "cancellable": False}, "on its way", "still cancel"),
        ({"status": "DELIVERED", "cancellable": False}, "delivered", "still cancel"),
        ({"status": "CANCELLED", "cancellable": False}, "cancelled", "still cancel"),
        (None, "your orders", "still cancel"),  # track_order failed: no promise either way
    ],
)
def test_a_no_to_a_placed_order_is_worded_by_its_real_status(
    order: dict[str, Any] | None, says: str, never: str | None
):
    text = already_placed_on_no(order)
    assert text.startswith("That order")
    assert says in text
    if never is not None:
        assert never not in text


# --- what the turn before leaves behind --------------------------------------------------------


@pytest.mark.parametrize(
    ("parts", "asked"),
    [
        ([], False),
        ([{"type": "clarify", "question": "Which one?", "chips": []}], True),
        ([{"type": "text", "text": "None here. "}, {"type": "text", "text": "Another?\n"}], True),
        ([{"type": "text", "text": "Another? Tell me."}], False),
        ([{"type": "text", "text": "None here. I can add the kulfi if you’d like."}], True),
        ([{"type": "text", "text": "Let me know which one. They are all mild."}], False),
        # "Shall I go ahead?" under a preview is about that order, which yes and no answer.
        ([{"type": "preview", "preview": {}}, {"type": "text", "text": "Shall I?"}], False),
    ],
)
def test_a_question_in_the_models_words_counts_as_asking(parts: list[Any], asked: bool):
    assert _Previous(parts=parts).asked is asked


def test_the_reply_is_pinned_to_the_language_of_the_message():
    def hint(language: Any) -> str | None:
        return language_hint(FALLBACK_INTENT.model_copy(update={"language": language}))

    assert "in English" in (hint("english") or "")
    # Seen in a real chat: an English question back to "हाँ पहला वाला".
    assert "in Hinglish" in (hint("hinglish") or "") and "in Devanagari" in (hint("hindi") or "")
    assert hint(None) is None


async def test_an_allergen_saved_from_the_chat_wakes_the_live_stream(
    sessionmaker: async_sessionmaker[AsyncSession], committed_preview: CommittedPreview
):
    turn = _Turn(
        user_id=committed_preview.user_id,
        chat_id="chat_t",
        message="I'm allergic to soy",
        now=lambda: datetime.now(UTC),
        model=None,
        intent_model=None,
        sessionmaker=sessionmaker,
        turn_id="turn_t",
        trace_id="tw_0123456789",
    )
    changes = Subscription(turn.user_id)
    try:
        assert (await turn._add_allergens(["soy"]))[0] == ["soy"]  # pyright: ignore[reportPrivateUsage]
        async with asyncio.timeout(1):
            await changes.wait(60)
        changes.clear()
        # Already known: nothing is written, so nothing is signalled.
        assert await turn._add_allergens(["soy"]) == ([], None)  # pyright: ignore[reportPrivateUsage]
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await changes.wait(60)
    finally:
        changes.close()
