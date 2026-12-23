"""What the model is shown of earlier turns: the last two whole, older ones as plain text.

Tool results (menus, searches, carts) are the bulk of a turn. Replaying every one from
twenty turns back would spend a free tier's tokens per minute on a single request, so only
the two most recent turns keep their tool calls and results, always in pairs (a provider
refuses a tool result whose call is missing, and the reverse). Older turns keep what the
user said and the assistant's final answer, within a character cap.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.core.users import create_eval_user
from twiggy.db.models import ChatTurn
from twiggy.genie.agent import _Turn  # pyright: ignore[reportPrivateUsage]
from twiggy.genie.history import (
    FULL_HISTORY_TURNS,
    OLDER_HISTORY_CHARS,
    build_history,
)

MENU = {"ok": True, "menu": [{"dish_id": f"D{i:04d}", "name": "x" * 80} for i in range(40)]}


def tool_turn(n: int, *, reply: str | None = None) -> list[ModelMessage]:
    """One turn as the agent stores it: the user's message, a tool call and its result,
    then the final answer."""
    call_id = f"call_{n}"
    return [
        ModelRequest(parts=[UserPromptPart(f"message {n}")]),
        ModelResponse(
            parts=[
                TextPart("Let me look."),
                ToolCallPart("get_menu", {"r": n}, tool_call_id=call_id),
            ]
        ),
        ModelRequest(parts=[ToolReturnPart("get_menu", MENU, tool_call_id=call_id)]),
        ModelResponse(parts=[TextPart(reply if reply is not None else f"answer {n}")]),
    ]


def tool_parts(messages: list[ModelMessage]) -> list[Any]:
    return [
        part
        for m in messages
        for part in m.parts
        if isinstance(part, ToolCallPart | ToolReturnPart | RetryPromptPart)
    ]


def shape(messages: list[ModelMessage]) -> list[tuple[str, list[tuple[str, Any]]]]:
    """Each message's kind and its parts' kinds and contents (no timestamps)."""
    return [
        (
            m.kind,
            [
                (p.part_kind, getattr(p, "content", None) or getattr(p, "tool_call_id", None))
                for p in m.parts
            ],
        )
        for m in messages
    ]


def size(messages: list[ModelMessage]) -> int:
    return len(ModelMessagesTypeAdapter.dump_json(messages))


def assert_pairs_complete(messages: list[ModelMessage]) -> None:
    calls = {p.tool_call_id for m in messages for p in m.parts if isinstance(p, ToolCallPart)}
    returns = {
        p.tool_call_id
        for m in messages
        for p in m.parts
        if isinstance(p, ToolReturnPart | RetryPromptPart) and p.tool_name is not None
    }
    assert calls == returns


def test_only_the_last_two_turns_keep_their_tool_parts():
    turns = [tool_turn(n) for n in range(10)]
    history = build_history(turns)
    assert FULL_HISTORY_TURNS == 2
    ids = {p.tool_call_id for p in tool_parts(history)}
    assert ids == {"call_8", "call_9"}
    assert_pairs_complete(history)
    # The last two turns are kept exactly as stored.
    assert history[-8:] == [*turns[8], *turns[9]]


def test_older_turns_keep_the_users_words_and_the_final_answer():
    history = build_history([tool_turn(n) for n in range(4)])
    assert shape(history[:-8]) == [
        ("request", [("user-prompt", "message 0")]),
        ("response", [("text", "answer 0")]),
        ("request", [("user-prompt", "message 1")]),
        ("response", [("text", "answer 1")]),
    ]


def test_the_history_is_bounded_however_long_the_conversation():
    short = size(build_history([tool_turn(n) for n in range(3)]))
    long = build_history([tool_turn(n, reply="y" * 900) for n in range(200)])
    assert_pairs_complete(long)
    assert {p.tool_call_id for p in tool_parts(long)} == {"call_198", "call_199"}
    older_text = sum(
        len(p.content)
        for m in long[:-8]
        for p in m.parts
        if isinstance(p, TextPart | UserPromptPart) and isinstance(p.content, str)
    )
    assert 0 < older_text <= OLDER_HISTORY_CHARS
    # Two whole turns plus the capped text: nowhere near 200 turns of menus.
    assert size(long) < short + 4 * OLDER_HISTORY_CHARS
    # The newest older turns are the ones kept.
    assert shape(long[-10:-8]) == [
        ("request", [("user-prompt", "message 197")]),
        ("response", [("text", "y" * 900)]),
    ]


def test_an_orphaned_tool_call_or_result_is_dropped_with_its_partner_missing():
    broken: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart("hi")]),
        ModelResponse(parts=[ToolCallPart("get_menu", {}, tool_call_id="lost")]),
        ModelRequest(parts=[ToolReturnPart("view_cart", {"ok": True}, tool_call_id="stray")]),
        ModelResponse(parts=[TextPart("done")]),
    ]
    history = build_history([broken])
    assert tool_parts(history) == []
    assert shape(history) == [
        ("request", [("user-prompt", "hi")]),
        ("response", [("text", "done")]),
    ]


def test_a_tool_retry_counts_as_its_calls_result():
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart("hi")]),
        ModelResponse(parts=[ToolCallPart("place_order", {}, tool_call_id="r1")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    "place_order", "Unknown tool name", tool_call_id="r1", outcome="retried"
                )
            ]
        ),
        ModelResponse(parts=[TextPart("I can't do that.")]),
    ]
    assert build_history([messages]) == messages


def test_no_turns_no_history():
    assert build_history([]) == []


async def test_a_turn_reads_its_history_through_the_cap(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    async with sessionmaker() as s:
        user = await create_eval_user(s, {"diet": "veg", "city": "Bengaluru"}, clock.now())
        for n in range(6):
            s.add(
                ChatTurn(
                    id=f"turn_{n}",
                    user_id=user.user_id,
                    chat_id="chat_long",
                    user_text=f"message {n}",
                    parts=[{"type": "text", "text": f"answer {n}"}],
                    model_messages=ModelMessagesTypeAdapter.dump_python(tool_turn(n), mode="json"),
                )
            )
            await s.flush()
        await s.commit()
    turn = _Turn(
        user_id=user.user_id,
        chat_id="chat_long",
        message="next",
        now=lambda: datetime.now(UTC),
        model=None,
        intent_model=None,
        sessionmaker=sessionmaker,
        turn_id="turn_next",
        trace_id="tw_0123456789",
    )
    previous = await turn._previous()  # pyright: ignore[reportPrivateUsage]
    assert previous.assistant_text == "answer 5"
    assert {p.tool_call_id for p in tool_parts(turn.history)} == {"call_4", "call_5"}
    assert_pairs_complete(turn.history)
