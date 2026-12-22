"""What the model is shown of earlier turns.

A turn's stored model messages carry every tool call and result it made: menus, searches,
carts. Replaying all of them from the last twenty turns would spend a free tier's tokens
per minute on one request, so `build_history` keeps:

- the most recent FULL_HISTORY_TURNS turns whole, tool calls and results included;
- older turns as the user's words and the assistant's final answer only, newest first,
  until OLDER_HISTORY_CHARS characters of their text are used.

Tool calls and their results are kept or dropped together: a provider refuses a result
whose call is missing (and a call left without its result), so any part without its
partner is dropped, whatever stored it.
"""

import dataclasses
from collections.abc import Sequence

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

FULL_HISTORY_TURNS = 2
OLDER_HISTORY_CHARS = 12_000
NO_REPLY = "(no reply)"


def _user_text(turn: Sequence[ModelMessage]) -> str | None:
    for message in turn:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    return part.content
    return None


def _final_text(turn: Sequence[ModelMessage]) -> str:
    for message in reversed(turn):
        if isinstance(message, ModelResponse):
            text = "".join(p.content for p in message.parts if isinstance(p, TextPart))
            if text.strip():
                return text
    return NO_REPLY


def _as_text(turn: Sequence[ModelMessage]) -> list[ModelMessage] | None:
    """An older turn as two plain messages, or None if it has no user text to anchor it."""
    said = _user_text(turn)
    if said is None:
        return None
    return [
        ModelRequest(parts=[UserPromptPart(said)]),
        ModelResponse(parts=[TextPart(_final_text(turn))]),
    ]


def _chars(messages: Sequence[ModelMessage]) -> int:
    return sum(
        len(part.content)
        for message in messages
        for part in message.parts
        if isinstance(part, TextPart | UserPromptPart) and isinstance(part.content, str)
    )


def _is_result(part: object) -> bool:
    return isinstance(part, ToolReturnPart) or (
        isinstance(part, RetryPromptPart) and part.tool_name is not None
    )


def paired(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """`messages` without any tool call that lacks its result or result that lacks its call;
    a message left with no parts is dropped."""
    calls = {
        part.tool_call_id
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    }
    results = {
        part.tool_call_id  # pyright: ignore[reportAttributeAccessIssue]
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if _is_result(part)
    }
    complete = calls & results
    out: list[ModelMessage] = []
    for message in messages:
        if isinstance(message, ModelResponse):
            parts = [
                p
                for p in message.parts
                if not isinstance(p, ToolCallPart) or p.tool_call_id in complete
            ]
        else:
            parts = [
                p
                for p in message.parts
                if not _is_result(p) or p.tool_call_id in complete  # pyright: ignore[reportAttributeAccessIssue]
            ]
        if len(parts) == len(message.parts):
            out.append(message)
        elif parts:
            out.append(dataclasses.replace(message, parts=parts))  # pyright: ignore[reportArgumentType]
    return out


def build_history(turns: Sequence[Sequence[ModelMessage]]) -> list[ModelMessage]:
    """The history for the next model run, from stored turns oldest first."""
    if not turns:
        return []
    recent = [message for turn in turns[-FULL_HISTORY_TURNS:] for message in turn]
    kept: list[list[ModelMessage]] = []
    budget = OLDER_HISTORY_CHARS
    for turn in reversed(turns[:-FULL_HISTORY_TURNS]):
        text = _as_text(turn)
        if text is None:
            continue
        cost = _chars(text)
        if cost > budget:
            break
        budget -= cost
        kept.append(text)
    older = [message for text in reversed(kept) for message in text]
    return paired([*older, *recent])
