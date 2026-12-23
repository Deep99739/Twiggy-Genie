"""A chat turn's row, from before it runs until its reply is stored.

`begin` stores the user's message, committed, before any model or tool runs, with status
`running`. The turn's end fills in the reply (`finish`), so a message is never lost and a
reply is never told to the user without being kept.

One turn runs per chat, whichever server process it is in: a unique index allows one running
row per chat, and `begin` holds the user's row while it looks and writes, so two messages at
once are taken one after the other. A message sent again under the same `message_id` finds
its own turn and starts nothing.

A running turn holds a lease of LEASE_SECONDS, renewed every RENEW_SECONDS while its server
is alive. A lease that has run out means that server is gone: `interrupt_dead` marks the turn
`interrupted`, with a line for the user. That is final. A server that was only slow finds out
when it next renews (`renew`) or is about to place an order (`note_placement`), and stops.
Leases go by the database's clock, the one clock every server shares.

An order may exist even though the turn that placed it never said so. `note_placement` stores
which preview was being ordered before the call is made, so `unanswered_placement` can name it
afterwards and the caller can look up what became of it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, literal, not_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.tokens import new_id
from twiggy.db.models import ChatTurn, User
from twiggy.genie import stream as ev
from twiggy.genie.tracing import new_trace_id

RUNNING = "running"
DONE = "done"
FAILED = "failed"
INTERRUPTED = "interrupted"

LEASE_SECONDS = 25.0
RENEW_SECONDS = 8.0

PLACE_ORDER = "place_order"
OUTCOME_UNKNOWN = "outcome_unknown"  # the code of a place_order call that gave no answer
SERVER_STOPPED = "server_stopped"
STOPPED = "stopped"  # by the user


def with_reference(message: str, trace_id: str | None) -> str:
    return f"{message} Reference: {trace_id}" if trace_id else message


def interrupted_notice(trace_id: str | None) -> dict[str, Any]:
    """An order may have been placed before the reply was cut off, so this never says that
    nothing happened."""
    words = "This reply was cut off. Check your cart and orders before you send it again."
    return ev.notice(INTERRUPTED, with_reference(words, trace_id))


# --- starting ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Started:
    chat_id: str
    turn_id: str
    trace_id: str


async def hold_user(session: AsyncSession, user_id: str) -> None:
    """Until this transaction ends, no other message of this user's is taken."""
    await session.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=True))


async def sent_before(session: AsyncSession, user_id: str, message_id: str) -> ChatTurn | None:
    return await session.scalar(
        select(ChatTurn).where(ChatTurn.user_id == user_id, ChatTurn.message_id == message_id)
    )


async def running_turn(session: AsyncSession, user_id: str, chat_id: str) -> ChatTurn | None:
    return await session.scalar(
        select(ChatTurn).where(
            ChatTurn.user_id == user_id, ChatTurn.chat_id == chat_id, ChatTurn.status == RUNNING
        )
    )


async def begin(
    session: AsyncSession, *, user_id: str, chat_id: str, message: str, message_id: str | None
) -> Started:
    """Store the message as a running turn and commit it."""
    turn = ChatTurn(
        id=new_id("turn"),
        user_id=user_id,
        chat_id=chat_id,
        user_text=message,
        parts=[],
        model_messages=[],
        status=RUNNING,
        message_id=message_id,
        lease_until=_lease(),
        trace_id=(trace_id := new_trace_id()),
    )
    turn_id = turn.id
    session.add(turn)
    await session.commit()
    return Started(chat_id=chat_id, turn_id=turn_id, trace_id=trace_id)


# --- while it runs -----------------------------------------------------------------------------


def _lease() -> Any:
    return func.clock_timestamp() + timedelta(seconds=LEASE_SECONDS)


async def renew(session: AsyncSession, turn_id: str, trace: dict[str, Any]) -> bool:
    """Keep the turn for LEASE_SECONDS more, with its trace so far. False: it is no longer
    this server's to finish (it was marked interrupted, or its chat was deleted)."""
    return await _while_running(session, turn_id, trace=trace)


async def note_brief(session: AsyncSession, turn_id: str, brief: dict[str, Any]) -> None:
    """Store what the chat's order brief is after this message, at once: it was said, whatever
    becomes of the reply."""
    await session.execute(update(ChatTurn).where(ChatTurn.id == turn_id).values(brief=brief))
    await session.commit()


async def note_placement(session: AsyncSession, turn_id: str, start: dict[str, Any]) -> bool:
    """Store that an order is about to be placed (`start`, the call's `tool_start`). Only when
    this is True may the call be made."""
    return await _while_running(session, turn_id, parts=_with_part(start))


def _with_part(part: dict[str, Any]) -> Any:
    return ChatTurn.parts.concat(literal([part], JSONB))


async def _while_running(session: AsyncSession, turn_id: str, **values: Any) -> bool:
    kept = await session.scalar(
        update(ChatTurn)
        .where(ChatTurn.id == turn_id, ChatTurn.status == RUNNING)
        .values(lease_until=_lease(), **values)
        .returning(ChatTurn.id)
    )
    await session.commit()
    return kept is not None


# --- ending ------------------------------------------------------------------------------------


async def finish(
    session: AsyncSession,
    turn_id: str,
    *,
    status: str,
    parts: list[dict[str, Any]],
    model_messages: list[Any],
    trace: dict[str, Any],
) -> None:
    """Store the reply. A turn already marked interrupted stays so (the user has been told, and
    may have moved on), but an order it placed is still added for them to see."""
    turn = await session.get(ChatTurn, turn_id, with_for_update=True)
    if turn is None:  # its chat was deleted meanwhile
        return
    if turn.status == RUNNING:
        # Orders the Confirm button added while this ran are kept.
        turn.parts = [*parts, *_orders_missing(turn.parts, parts)]
        turn.model_messages = model_messages
        turn.status = status
        turn.lease_until = None
    else:
        turn.parts = [*turn.parts, *_orders_missing(parts, turn.parts)]
    turn.trace = trace
    await session.commit()


def _orders_missing(
    source: Sequence[dict[str, Any]], shown: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    ids = {p["order"]["order_id"] for p in shown if p.get("type") == "order"}
    return [p for p in source if p.get("type") == "order" and p["order"]["order_id"] not in ids]


async def interrupt(session: AsyncSession, turn_id: str, trace: dict[str, Any]) -> None:
    """End a turn that cannot be finished: the server is stopping."""
    turn = await session.get(ChatTurn, turn_id, with_for_update=True)
    if turn is not None and turn.status == RUNNING:
        _mark_interrupted(turn, trace)
    await session.commit()


async def interrupt_dead(session: AsyncSession, user_id: str) -> None:
    """Mark the user's turns whose server is gone as interrupted."""
    dead = await session.scalars(
        select(ChatTurn)
        .where(
            ChatTurn.user_id == user_id,
            ChatTurn.status == RUNNING,
            ChatTurn.lease_until < func.clock_timestamp(),
        )
        .with_for_update(skip_locked=True)
    )
    for turn in dead.all():
        _mark_interrupted(turn, {**(turn.trace or {}), "failure": SERVER_STOPPED})
    await session.commit()


def _mark_interrupted(turn: ChatTurn, trace: dict[str, Any]) -> None:
    """Of the reply only what `note_placement` stored is kept, so nothing in it (a preview,
    say) can be taken by a later turn for something the user was shown."""
    turn.parts = [*turn.parts, interrupted_notice(turn.trace_id)]
    turn.status = INTERRUPTED
    turn.lease_until = None
    turn.trace = trace


# --- an order nobody was told about ------------------------------------------------------------


def unanswered_placement(parts: Sequence[dict[str, Any]]) -> str | None:
    """The confirmation id a turn tried to order without ever hearing back, if any."""
    if any(p.get("type") == "order" for p in parts):
        return None
    answered = {
        p.get("id")
        for p in parts
        if p.get("type") == "tool_end"
        and ((p.get("result") or {}).get("error") or {}).get("code") != OUTCOME_UNKNOWN
    }
    for part in parts:
        if part.get("type") == "tool_start" and part.get("name") == PLACE_ORDER:
            confirmation_id = (part.get("input") or {}).get("confirmation_id")
            if part.get("id") not in answered and isinstance(confirmation_id, str):
                return confirmation_id
    return None


async def add_order(session: AsyncSession, turn_id: str, part: dict[str, Any]) -> None:
    """Add an `order` part to a stored turn, once."""
    shown = [{"type": "order", "order": {"order_id": part["order"]["order_id"]}}]
    await session.execute(
        update(ChatTurn)
        .where(ChatTurn.id == turn_id, not_(ChatTurn.parts.contains(shown)))
        .values(parts=_with_part(part))
    )
    await session.commit()
