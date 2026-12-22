"""/api/chat: talk to Genie. Conversations live on the server; the browser sends only the
new message.

`POST /api/chat` takes `{"message": str}` (1 to MAX_CHAT_MESSAGE_CHARS characters), and
optionally `"voice": bool` (strictly a JSON boolean; true adds one `speech` event before
`done`) and `"chat_id"`: one of the caller's chats, null to start a new one, or left out to
carry on with the latest. It answers `text/event-stream` (see twiggy.genie.stream for the
events), with the chat's id in the CHAT_ID_HEADER header.
Before a turn starts the route checks, in order: who is calling (a bearer token, or the
session cookie with the CSRF rule), the body, the mock header, the per-user turn limit and
the chat. A refusal is a plain JSON error, never a stream. `GET` lists the last
HISTORY_LIMIT turns of the caller's latest chat (or of `?chat_id=`), the tool results of all
but the newest FULL_RESULT_TURNS cut to `{ok, code}` (`trim_results`); `DELETE` clears every
chat the caller has.

`GET /api/chats` lists the caller's chats, the latest first, each titled by its first
message; `DELETE /api/chats/{chat_id}` deletes one.

`POST /api/chat/parts` takes `{"order_id": str}` (and optionally `"chat_id"`) and records
that order on the chat's latest turn, for an order placed outside the stream (the chat's
Confirm button posts to /api/v1/orders). The client names the order and nothing else: the
server reads it back through `track_order` (so it must be the caller's, else 404) and
stores its own `order` part, the same one a typed yes stores. An order already shown in any
turn is never added again, so a retry, a double click or a typed yes that placed it change
nothing.

Tests script the models with the `x-genie-mock` header: base64 JSON
`{"intent": Intent | null, "steps": [MockStep, ...]}`. It is read only when
ALLOW_MOCK_MODELS is set (production refuses to start with it); otherwise it is ignored
without being parsed, so it can never fail or change a request.
"""

import base64
import binascii
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from pydantic_ai.models import Model
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette import EventSourceResponse

from twiggy.api.deps import ApiError, ClockDep, UserDep, read_json, request_sessionmaker
from twiggy.config import get_settings
from twiggy.core.constants import CHAT_TURNS_PER_MINUTE, MAX_CHAT_MESSAGE_CHARS
from twiggy.core.ratelimit import hit_rate_limit, retry_after_seconds
from twiggy.core.tokens import new_id
from twiggy.db.models import ChatTurn
from twiggy.genie.agent import run_turn
from twiggy.genie.intent import FALLBACK_INTENT, Intent
from twiggy.genie.models import MockStep, MockToolCall, mock_model
from twiggy.genie.stream import order as order_part
from twiggy.genie.stream import sse
from twiggy.mcp.tools import run_tool

router = APIRouter(prefix="/api/chat")
chats_router = APIRouter(prefix="/api/chats")

MOCK_HEADER = "x-genie-mock"
MAX_ORDER_ID_CHARS = 100
CHAT_ID_HEADER = "x-chat-id"
MAX_CHAT_ID_CHARS = 100
CHATS_LIMIT = 50  # chats listed, newest first
CHAT_TITLE_CHARS = 80
HISTORY_LIMIT = 50  # turns GET returns, newest kept
# GET keeps whole tool results for this many of the newest turns, whose cards are the ones
# still in use; older tool_end results are cut to {ok, code}. Preview, order and clarify
# parts are never cut: they are the cards that confirm and track orders.
FULL_RESULT_TURNS = 5
STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}
# A comment line (": ping") this often while a turn is quiet (a slow model call, say), so
# a proxy does not drop the connection as idle. Clients ignore comments.
PING_SECONDS = 15


# --- mock models (tests only) ----------------------------------------------------------------


class MockScript(BaseModel):
    intent: Intent | None = None
    steps: list[MockStep] = []


@dataclass(frozen=True)
class GenieMocks:
    model: Model
    intent_model: Model


def read_mock_header(headers: Mapping[str, str]) -> GenieMocks | None:
    """The scripted models in `x-genie-mock`, or None.

    None whenever ALLOW_MOCK_MODELS is off, without reading the header at all. With it on,
    a header that is not base64 JSON of a `MockScript` is a 400. A script with no intent
    acts on the fallback intent; one with no steps fails at its first model call.
    """
    if not get_settings().ALLOW_MOCK_MODELS:
        return None
    raw = headers.get(MOCK_HEADER)
    if raw is None:
        return None
    try:
        script = MockScript.model_validate(json.loads(base64.b64decode(raw, validate=True)))
    except (binascii.Error, ValueError, ValidationError):
        raise ApiError(
            400,
            "invalid_input",
            f"{MOCK_HEADER} must be base64 JSON: {{intent, steps}}.",
        ) from None
    intent = script.intent if script.intent is not None else FALLBACK_INTENT
    intent_step = MockStep(tool_calls=[MockToolCall(name="final_result", args=intent.model_dump())])
    return GenieMocks(model=mock_model(script.steps), intent_model=mock_model([intent_step]))


# --- routes ----------------------------------------------------------------------------------


def _message(body: Any) -> str:
    message = body.get("message") if isinstance(body, dict) else None
    if not isinstance(message, str) or not message.strip() or len(message) > MAX_CHAT_MESSAGE_CHARS:
        raise ApiError(
            422,
            "invalid_input",
            f'Send {{"message": text}} with 1 to {MAX_CHAT_MESSAGE_CHARS:,} characters.',
            details={"field": "message"},
        )
    return message


def _voice(body: Any) -> bool:
    """`voice`, if sent, must be a JSON boolean (not "true", 1 or null)."""
    if not isinstance(body, dict) or "voice" not in body:
        return False
    voice = body["voice"]
    if not isinstance(voice, bool):
        raise ApiError(
            422, "invalid_input", '"voice" must be true or false.', details={"field": "voice"}
        )
    return voice


NEW_CHAT = ""  # `_chat_id`'s answer for an explicit null


def _chat_id(body: Any) -> str | None:
    """`chat_id` from the body: NEW_CHAT for null, None when it is left out."""
    if not isinstance(body, dict) or "chat_id" not in body:
        return None
    chat_id = body["chat_id"]
    if chat_id is None:
        return NEW_CHAT
    if not isinstance(chat_id, str) or not chat_id or len(chat_id) > MAX_CHAT_ID_CHARS:
        raise ApiError(
            422,
            "invalid_input",
            '"chat_id" must be the id of a chat, or null for a new one.',
            details={"field": "chat_id"},
        )
    return chat_id


def _no_such_chat() -> ApiError:
    return ApiError(404, "not_found", "That chat isn't here any more.")


async def _find_chat(session: AsyncSession, user_id: str, wanted: str | None) -> str | None:
    """The caller's chat `wanted`, or their latest (None if they have none). Somebody
    else's chat is a 404, the same as one that does not exist."""
    query = select(ChatTurn.chat_id).where(ChatTurn.user_id == user_id)
    if wanted is not None:
        query = query.where(ChatTurn.chat_id == wanted)
    found = await session.scalar(
        query.order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc()).limit(1)
    )
    if wanted is not None and found is None:
        raise _no_such_chat()
    return found


@router.post("")
async def chat(request: Request, user_id: UserDep, clock: ClockDep) -> EventSourceResponse:
    # The message is checked before anything reads it (the yes/no classifier included).
    payload = await read_json(request)
    message = _message(payload)
    voice = _voice(payload)
    wanted = _chat_id(payload)
    mocks = read_mock_header(request.headers)

    maker = request_sessionmaker(request)
    now = clock()
    async with maker() as session:
        limited = await hit_rate_limit(session, f"chat:{user_id}", CHAT_TURNS_PER_MINUTE, now)
        await session.commit()
    if limited:
        raise ApiError(
            429,
            "rate_limited",
            "Too many messages; wait a moment and try again.",
            headers={"Retry-After": str(retry_after_seconds(now))},
        )
    chat_id = None
    if wanted != NEW_CHAT:
        async with maker() as session:
            chat_id = await _find_chat(session, user_id, wanted)
    if chat_id is None:
        chat_id = new_id("chat")

    events = run_turn(
        user_id=user_id,
        chat_id=chat_id,
        message=message,
        now=clock,
        model=mocks.model if mocks is not None else None,
        intent_model=mocks.intent_model if mocks is not None else None,
        sessionmaker=maker,
        voice=voice,
    )

    async def body() -> AsyncIterator[bytes]:
        async for event in events:
            yield sse(event)

    # sse() frames each event itself; sep="\n" makes the pings match.
    headers = {**STREAM_HEADERS, CHAT_ID_HEADER: chat_id}
    return EventSourceResponse(body(), headers=headers, ping=PING_SECONDS, sep="\n")


def trim_results(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`parts` with each tool_end's result cut to `{ok, code}`; every other part as is."""
    out: list[dict[str, Any]] = []
    for part in parts:
        if part.get("type") == "tool_end":
            result = part.get("result")
            result = result if isinstance(result, dict) else {}
            error = result.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            part = {**part, "result": {"ok": result.get("ok") is True, "code": code}}
        out.append(part)
    return out


@router.get("")
async def history(request: Request, user_id: UserDep, chat_id: str | None = None) -> JSONResponse:
    async with request_sessionmaker(request)() as session:
        found = await _find_chat(session, user_id, chat_id)
        rows = (
            await session.execute(
                select(ChatTurn.user_text, ChatTurn.parts, ChatTurn.created_at)
                .where(ChatTurn.user_id == user_id, ChatTurn.chat_id == found)
                .order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc())
                .limit(HISTORY_LIMIT)
            )
        ).all()
    turns = [
        {
            "user_text": row.user_text,
            "parts": row.parts if newest < FULL_RESULT_TURNS else trim_results(row.parts),
            "created_at": row.created_at.isoformat(),
        }
        for newest, row in reversed(list(enumerate(rows)))
    ]
    return JSONResponse({"chat_id": found, "turns": turns})


@router.delete("")
async def clear(request: Request, user_id: UserDep) -> JSONResponse:
    async with request_sessionmaker(request)() as session:
        await session.execute(delete(ChatTurn).where(ChatTurn.user_id == user_id))
        await session.commit()
    return JSONResponse({"ok": True})


def _title(first_message: str) -> str:
    title = " ".join(first_message.split())
    return title if len(title) <= CHAT_TITLE_CHARS else f"{title[: CHAT_TITLE_CHARS - 1]}…"


@chats_router.get("")
async def list_chats(request: Request, user_id: UserDep) -> JSONResponse:
    mine = ChatTurn.user_id == user_id
    first = (
        select(ChatTurn.chat_id, ChatTurn.user_text)
        .distinct(ChatTurn.chat_id)
        .where(mine)
        .order_by(ChatTurn.chat_id, ChatTurn.created_at, ChatTurn.id)
        .subquery()
    )
    last = (
        select(ChatTurn.chat_id, func.max(ChatTurn.created_at).label("at"))
        .where(mine)
        .group_by(ChatTurn.chat_id)
        .subquery()
    )
    async with request_sessionmaker(request)() as session:
        rows = (
            await session.execute(
                select(first.c.chat_id, first.c.user_text, last.c.at)
                .join(last, last.c.chat_id == first.c.chat_id)
                .order_by(last.c.at.desc())
                .limit(CHATS_LIMIT)
            )
        ).all()
    chats = [
        {"chat_id": row.chat_id, "title": _title(row.user_text), "updated_at": row.at.isoformat()}
        for row in rows
    ]
    return JSONResponse({"chats": chats})


@chats_router.delete("/{chat_id}")
async def delete_chat(request: Request, user_id: UserDep, chat_id: str) -> JSONResponse:
    async with request_sessionmaker(request)() as session:
        gone = await session.scalars(
            delete(ChatTurn)
            .where(ChatTurn.user_id == user_id, ChatTurn.chat_id == chat_id)
            .returning(ChatTurn.id)
        )
        if not gone.all():
            raise _no_such_chat()
        await session.commit()
    return JSONResponse({"ok": True})


def _order_id(body: Any) -> str:
    order_id = body.get("order_id") if isinstance(body, dict) else None
    if not isinstance(order_id, str) or not order_id.strip() or len(order_id) > MAX_ORDER_ID_CHARS:
        raise ApiError(
            422,
            "invalid_input",
            'Send {"order_id": id} for an order you placed.',
            details={"field": "order_id"},
        )
    return order_id


@router.post("/parts")
async def add_order_part(request: Request, user_id: UserDep, clock: ClockDep) -> JSONResponse:
    payload = await read_json(request)
    order_id = _order_id(payload)
    wanted = _chat_id(payload) or None  # an order always belongs to a chat there is
    maker = request_sessionmaker(request)
    tracked = await run_tool(maker, user_id, "track_order", {"order_id": order_id}, clock)
    if tracked.get("ok") is not True:
        code = (tracked.get("error") or {}).get("code")
        if code in {"not_found", "invalid_input"}:
            raise ApiError(404, "not_found", "No order with that id.")
        raise ApiError(500, "internal_error", "Could not read that order. Try again.")
    part = order_part(tracked["order"])

    async with maker() as session:
        chat_id = await _find_chat(session, user_id, wanted)
        # The chat's latest turn, locked: two requests for one order append it once.
        turn = await session.scalar(
            select(ChatTurn)
            .where(ChatTurn.user_id == user_id, ChatTurn.chat_id == chat_id)
            .order_by(ChatTurn.created_at.desc(), ChatTurn.id.desc())
            .limit(1)
            .with_for_update()
        )
        if turn is None:
            raise ApiError(409, "no_chat_turn", "There is no chat to add the order to.")
        shown = await session.scalar(
            select(ChatTurn.id)
            .where(
                ChatTurn.user_id == user_id,
                ChatTurn.parts.contains([{"type": "order", "order": {"order_id": order_id}}]),
            )
            .limit(1)
        )
        if shown is None:
            turn.parts = [*turn.parts, part]
            await session.commit()
    return JSONResponse({"ok": True, "appended": shown is None, "part": part})
