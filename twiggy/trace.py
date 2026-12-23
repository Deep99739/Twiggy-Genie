"""Look into one Genie reply by its reference: the "tw_…" a user is shown when a reply fails.

    python -m twiggy.trace tw_AbCdEf1234            what the reply did, step by step
    python -m twiggy.trace tw_AbCdEf1234 --eval     a draft eval task for the same message

Reads the database in DATABASE_URL, as the app does, and changes nothing. The trace has no
message text. The draft task needs the user's words, and leaves out their email, name and
address wherever they typed them; its `expect` is empty for a person to fill in, and the eval
harness refuses the task until then.
"""

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Iterable
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.db.models import Address, ChatTurn, Profile, User
from twiggy.db.session import get_engine, get_sessionmaker

REMOVED = "[removed]"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MIN_NAME_CHARS = 3  # a shorter part of a name is left: it is too likely another word
MIN_ADDRESS_CHARS = 4


async def find_turn(session: AsyncSession, reference: str) -> ChatTurn | None:
    return await session.scalar(select(ChatTurn).where(ChatTurn.trace_id == reference))


# --- the trace ---------------------------------------------------------------------------------


def describe(turn: ChatTurn) -> str:
    """The turn's trace as a few lines of plain text."""
    trace = turn.trace or {}
    started = turn.created_at.isoformat(timespec="seconds")
    lines = [
        f"{turn.trace_id}  {turn.status}",
        f"started   {started}",
        f"took      {_ms(trace.get('ms'))}",
        f"failure   {trace.get('failure') or 'none'}",
    ]
    if turn.status == "running":
        lines.append("It is still running, or its server has just stopped: this is it so far.")
    models = trace.get("model_calls") or []
    lines += ["", f"model calls ({len(models)})"]
    lines += [f"  {_model_call(call)}" for call in models]
    tools = trace.get("tool_calls") or []
    lines += ["", f"tool calls ({len(tools)})"]
    lines += [f"  {_ms(call['ms']):>9}  {call['name']}: {call['code']}" for call in tools]
    return "\n".join(lines)


def _ms(value: int | None) -> str:
    return "unknown" if value is None else f"{value:,} ms"


def _model_call(call: dict[str, Any]) -> str:
    if call["failure"]:
        said = f"failed, {call['failure']}"
    else:
        said = (
            f"{call['input_tokens']:,} tokens in ({call['cached_input_tokens']:,} cached), "
            f"{call['output_tokens']:,} out"
        )
    return f"{_ms(call['ms']):>9}  {call['model']}: {said}"


# --- the draft eval task -----------------------------------------------------------------------


def without_personal_details(text: str, *, name: str, addresses: Iterable[str]) -> str:
    """`text` with email addresses, the user's name (each word of it) and their address (each
    part of it) taken out."""
    address_parts = [p.strip() for line in addresses for p in (line, *line.split(","))]
    private = {p for p in address_parts if len(p) >= MIN_ADDRESS_CHARS}
    private |= {w for w in (name, *name.split()) if len(w) >= MIN_NAME_CHARS}
    text = EMAIL.sub(REMOVED, text)
    for words in sorted(private, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", REMOVED, text, flags=re.IGNORECASE)
    return text


async def draft_task(session: AsyncSession, turn: ChatTurn) -> dict[str, Any]:
    """The turn's message in the shape of `eval/suites/*.json`, with the user's profile as it
    is now."""
    user = await session.get_one(User, turn.user_id)
    profile = await session.get(Profile, turn.user_id)
    lines = await session.scalars(select(Address.line).where(Address.user_id == turn.user_id))
    about: dict[str, Any] = {"diet": None, "allergens": [], "city": None}
    if profile is not None:
        about = {
            "diet": profile.diet,
            "allergens": [*profile.allergens, *profile.allergens_untracked],
            "city": profile.city,
        }
        if profile.budget is not None:
            about["budget"] = profile.budget
    text = without_personal_details(turn.user_text, name=user.name, addresses=lines.all())
    return {"id": 0, "group": "from_trace", "profile": about, "text": text, "expect": {}}


async def _is_first(session: AsyncSession, turn: ChatTurn) -> bool:
    earlier = exists().where(
        ChatTurn.user_id == turn.user_id,
        ChatTurn.chat_id == turn.chat_id,
        ChatTurn.created_at < turn.created_at,
    )
    return not await session.scalar(select(earlier))


# --- the command -------------------------------------------------------------------------------


async def run(reference: str, *, as_task: bool) -> int:
    async with get_sessionmaker()() as session:
        turn = await find_turn(session, reference)
        if turn is None:
            print(f"No reply has the reference {reference}.", file=sys.stderr)
            return 1
        if not as_task:
            print(describe(turn))
            return 0
        print(json.dumps(await draft_task(session, turn), indent=2, ensure_ascii=False))
        print("Fill in expect and id, and read the text once more.", file=sys.stderr)
        if not await _is_first(session, turn):
            print("Earlier messages in that chat are not part of this draft.", file=sys.stderr)
        return 0


async def _main(reference: str, *, as_task: bool) -> int:
    try:
        return await run(reference, as_task=as_task)
    finally:
        await get_engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        prog="python -m twiggy.trace", description="Look into one Genie reply by its reference."
    )
    parser.add_argument("reference", help='the "tw_…" shown with a failed reply')
    parser.add_argument("--eval", action="store_true", help="print a draft eval task instead")
    options = parser.parse_args()
    sys.exit(asyncio.run(_main(options.reference, as_task=options.eval)))
