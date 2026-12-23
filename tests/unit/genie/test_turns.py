"""A chat turn's row: claimed, renewed, finished, or found dead."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import Clock
from twiggy.core.users import create_eval_user
from twiggy.db.models import ChatTurn
from twiggy.genie import turns

Maker = async_sessionmaker[AsyncSession]

START = {
    "type": "tool_start",
    "id": "srv_1",
    "name": "place_order",
    "input": {"confirmation_id": "conf_1"},
}
ORDER = {"type": "order", "order": {"order_id": "ord_1"}}
OTHER_ORDER = {"type": "order", "order": {"order_id": "ord_2"}}


def end(**result: Any) -> dict[str, Any]:
    return {"type": "tool_end", "id": "srv_1", "name": "place_order", "result": result, "ms": 1}


@pytest.fixture
async def user_id(sessionmaker: Maker, clock: Clock) -> str:
    async with sessionmaker() as s:
        user = await create_eval_user(s, {"diet": "veg", "city": "Pune"}, clock.now())
        await s.commit()
    return user.user_id


async def begin(sessionmaker: Maker, user_id: str, message_id: str | None = None) -> turns.Started:
    async with sessionmaker() as s:
        return await turns.begin(
            s, user_id=user_id, chat_id="chat_1", message="hi", message_id=message_id
        )


async def read(sessionmaker: Maker, turn_id: str) -> ChatTurn:
    async with sessionmaker() as s:
        return await s.get_one(ChatTurn, turn_id)


async def finish(sessionmaker: Maker, turn_id: str, *parts: dict[str, Any]) -> None:
    async with sessionmaker() as s:
        await turns.finish(
            s, turn_id, status="done", parts=list(parts), model_messages=[], trace={"ms": 1}
        )


async def expire(sessionmaker: Maker, user_id: str) -> None:
    async with sessionmaker() as s:
        await s.execute(
            update(ChatTurn).values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )
        await s.commit()
        await turns.interrupt_dead(s, user_id)


async def test_the_database_allows_one_running_turn_a_chat(sessionmaker: Maker, user_id: str):
    first = await begin(sessionmaker, user_id)
    with pytest.raises(IntegrityError, match="uq_chat_turns_user_id_chat_id_running"):
        await begin(sessionmaker, user_id)
    await finish(sessionmaker, first.turn_id)
    await begin(sessionmaker, user_id)


async def test_the_database_allows_a_message_id_once(sessionmaker: Maker, user_id: str):
    first = await begin(sessionmaker, user_id, "m1")
    await finish(sessionmaker, first.turn_id)
    with pytest.raises(IntegrityError, match="uq_chat_turns_user_id_message_id"):
        await begin(sessionmaker, user_id, "m1")


async def test_only_a_turn_whose_lease_ran_out_is_interrupted(sessionmaker: Maker, user_id: str):
    started = await begin(sessionmaker, user_id)
    async with sessionmaker() as s:
        await turns.interrupt_dead(s, user_id)
    assert (await read(sessionmaker, started.turn_id)).status == "running"
    await expire(sessionmaker, user_id)
    turn = await read(sessionmaker, started.turn_id)
    assert turn.status == "interrupted" and turn.lease_until is None
    assert turn.parts == [turns.interrupted_notice(started.trace_id)]


async def test_an_interrupted_turn_can_be_neither_renewed_nor_place(
    sessionmaker: Maker, user_id: str
):
    started = await begin(sessionmaker, user_id)
    async with sessionmaker() as s:
        assert await turns.renew(s, started.turn_id, {})
    await expire(sessionmaker, user_id)
    async with sessionmaker() as s:
        assert not await turns.renew(s, started.turn_id, {})
        assert not await turns.note_placement(s, started.turn_id, START)
    assert START not in (await read(sessionmaker, started.turn_id)).parts


async def test_a_late_reply_adds_only_its_order_to_an_interrupted_turn(
    sessionmaker: Maker, user_id: str
):
    started = await begin(sessionmaker, user_id)
    async with sessionmaker() as s:
        assert await turns.note_placement(s, started.turn_id, START)
    await expire(sessionmaker, user_id)
    await finish(sessionmaker, started.turn_id, START, end(ok=True), ORDER, {"type": "text"})
    turn = await read(sessionmaker, started.turn_id)
    assert turn.status == "interrupted"
    assert turn.parts == [START, turns.interrupted_notice(started.trace_id), ORDER]


async def test_an_order_confirmed_while_the_turn_ran_is_kept(sessionmaker: Maker, user_id: str):
    started = await begin(sessionmaker, user_id)
    async with sessionmaker() as s:
        await turns.add_order(s, started.turn_id, OTHER_ORDER)
        await turns.add_order(s, started.turn_id, OTHER_ORDER)
    await finish(sessionmaker, started.turn_id, {"type": "text", "text": "Hi"})
    turn = await read(sessionmaker, started.turn_id)
    assert turn.parts == [{"type": "text", "text": "Hi"}, OTHER_ORDER]


async def test_a_deleted_chat_stays_deleted(sessionmaker: Maker, user_id: str):
    started = await begin(sessionmaker, user_id)
    async with sessionmaker() as s:
        await s.delete(await s.get_one(ChatTurn, started.turn_id))
        await s.commit()
    await finish(sessionmaker, started.turn_id)
    async with sessionmaker() as s:
        assert (await s.scalars(select(ChatTurn))).all() == []


@pytest.mark.parametrize(
    ("parts", "confirmation_id"),
    [
        ([], None),
        ([START], "conf_1"),
        ([START, turns.interrupted_notice("tw_1")], "conf_1"),
        ([START, end(ok=False, error={"code": "outcome_unknown"})], "conf_1"),
        ([START, end(ok=True)], None),
        ([START, end(ok=False, error={"code": "quote_expired"})], None),
        ([START, ORDER], None),
        ([{**START, "name": "view_cart"}], None),
    ],
)
def test_unanswered_placement(parts: list[dict[str, Any]], confirmation_id: str | None):
    assert turns.unanswered_placement(parts) == confirmation_id
