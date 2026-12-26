"""What the user asked for holds for the whole chat, whatever the model does with it, and an
order takes one step of the model's."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.test_chat import (  # noqa: F401  (fixtures)
    ORDER,
    Chat,
    Orders,
    chat,
    drafts,
    orders,
    previewed,
    rest,
    token,
)
from twiggy.core.types import Ctx
from twiggy.db.models import ChatTurn, Profile
from twiggy.genie import turns
from twiggy.genie.agent import run_turn

VAGUE = {**ORDER, "has_target": False}
TOTAL = "That comes to ₹{}. Shall I place the order?"


def says(text: str) -> dict[str, Any]:
    return {"text": text}


def errors(turn: Any) -> list[str]:
    return [e["result"]["error"]["code"] for e in turn.of("tool_end") if not e["ok"]]


# --- one step -----------------------------------------------------------------------------------


async def test_an_order_is_one_step(chat: Chat, token: str, orders: Orders):  # noqa: F811
    steps = [drafts("D0001", "D0005", note="These are the best rated")]
    t = await chat(token, "a dosa and idli", {"intent": ORDER, "steps": steps})
    assert t.tool_calls == ["add_to_cart", "add_to_cart", "preview_order"]
    starts, ends = t.of("tool_start"), t.of("tool_end")
    assert [e["id"] for e in starts] == [e["id"] for e in ends] and len(
        {e["id"] for e in ends}
    ) == 3
    assert all(e["ok"] for e in ends)
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    assert t.text == "These are the best rated. " + TOTAL.format(629)
    assert t.model_calls == 2  # the intent and the draft
    assert await orders(token) == []
    assert (await chat(token, "yes")).of("order") and len(await orders(token)) == 1


async def test_a_note_that_says_it_is_ordered_is_not_shown(chat: Chat, token: str):  # noqa: F811
    steps = [drafts("D0001", note="I've ordered the dosa, as it is highly rated")]
    t = await chat(token, "a dosa", {"intent": ORDER, "steps": steps})
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    assert t.text.startswith("That comes to ")


async def test_a_refused_dish_stops_the_draft(chat: Chat, token: str, rest: Any):  # noqa: F811
    """D0010 has peanut, which this user is allergic to."""
    steps = [drafts("D0001", "D0010", "D0005"), says("The lemon rice has peanut. Without it?")]
    t = await chat(token, "dosa, lemon rice, idli", {"intent": ORDER, "steps": steps})
    assert errors(t) == ["allergen_conflict"] and t.of("preview") == []
    assert t.tool_calls == ["add_to_cart", "add_to_cart"] and t.text == steps[1]["text"]
    cart = (await rest(token, "GET", "/api/v1/cart")).json()["cart"]
    assert [line["dish_id"] for line in cart["lines"]] == ["D0001"]


async def test_the_last_line_is_in_the_users_language(chat: Chat, token: str):  # noqa: F811
    hinglish = {**ORDER, "language": "hinglish"}
    t = await chat(token, "ek dosa mangwa do", {"intent": hinglish, "steps": [drafts("D0001")]})
    assert t.text == "Total ₹343 hai. Order kar doon?"


# --- what stands --------------------------------------------------------------------------------


async def test_only_from_there_outlives_you_choose(chat: Chat, token: str):  # noqa: F811
    text = "a masala dosa from Moonlight Tiffin Room, only from there"
    intent = {**ORDER, "dish": "masala dosa", "restaurant": "Moonlight Tiffin Room"}
    await chat(token, text, {"intent": intent, "steps": [says("There is no such place. Other?")]})
    steps = [drafts("D0008"), says("I can only find it elsewhere.")]
    t = await chat(token, "you choose", {"intent": VAGUE, "steps": steps})
    assert errors(t) == ["not_as_asked"] and t.of("preview") == []
    # The user says otherwise.
    t = await chat(token, "ok, anywhere is fine", {"intent": VAGUE, "steps": steps[:1]})
    assert t.text == TOTAL.format(286)


async def test_only_from_there_outlives_go_ahead(chat: Chat, token: str):  # noqa: F811
    """Even when the intent model reads "go ahead" as "from anywhere"."""
    closed = says("Dosa Junction 7 is closed, so I can't order there. I won't order elsewhere.")
    ask = "A masala dosa from Dosa Junction 7. Only from there."
    asked = {**ORDER, "dish": "masala dosa"}
    await chat(token, ask, {"intent": asked, "steps": [closed]})
    misread = {**VAGUE, "drops": ["restaurant"]}
    steps = [drafts("D0008"), says("Only they were asked for.")]
    t = await chat(token, "Go ahead and order it.", {"intent": misread, "steps": steps})
    assert errors(t) == ["not_as_asked"] and t.of("preview") == []


async def test_the_limit_goes_with_the_first_search_and_every_preview(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
):
    await chat(token, "a dosa under 300", {"intent": ORDER, "steps": [says("Which one?")]})
    find = {"tool_calls": [{"name": "search_restaurants", "args": {"query": "dosa"}}]}
    steps = [find, find, drafts("D0001"), says("That one is ₹343. Want it?")]
    t = await chat(token, "you choose", {"intent": VAGUE, "steps": steps})
    first, wider = (e["result"] for e in t.of("tool_end")[:2])
    prices = [
        [d["price"] for r in found["restaurants"] for d in r["matching_dishes"]]
        for found in (first, wider)
    ]
    assert max(prices[0]) <= 300 < max(prices[1])
    assert errors(t) == ["over_request_budget"] and t.of("preview") == []
    # A yes to that price is a yes to it.
    preview = {"tool_calls": [{"name": "preview_order", "args": {}}]}
    t = await chat(token, "yes", {"intent": VAGUE, "steps": [preview]})
    assert t.text == TOTAL.format(343)


async def test_an_allergen_left_out_of_this_order_only(chat: Chat, token: str):  # noqa: F811
    """ "No nuts" said once, not saved to the profile, and dropped by the model: D0004 has them."""
    await chat(token, "breakfast without tree nuts", {"intent": ORDER, "steps": [says("Upma?")]})
    steps = [drafts("D0004"), says("That has nuts.")]
    t = await chat(token, "you choose", {"intent": VAGUE, "steps": steps})
    assert errors(t) == ["not_as_asked"]


async def test_an_order_ends_what_was_asked(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    sessionmaker: async_sessionmaker[AsyncSession],
):
    await chat(token, "a dosa under 300", {"intent": ORDER, "steps": [drafts("D0008")]})
    async with sessionmaker() as session:
        assert await session.scalar(select(ChatTurn.brief).where(ChatTurn.brief.is_not(None))) == {
            "max_price": 300
        }
    assert (await chat(token, "yes")).of("order")
    t = await chat(token, "a mysore dosa", {"intent": ORDER, "steps": [drafts("D0001")]})
    assert t.text == TOTAL.format(343)


async def test_what_was_asked_survives_a_turn_that_failed(chat: Chat, token: str):  # noqa: F811
    asked = {**ORDER, "dish": "dosa"}
    await chat(token, "a dosa under 300", {"intent": asked, "steps": []}, expect_error=True)
    steps = [drafts("D0001"), says("Too much.")]
    t = await chat(token, "try again", {"intent": VAGUE, "steps": steps})
    assert errors(t) == ["over_request_budget"]


async def test_one_chat_does_not_hold_another_to_its_limit(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
):
    await chat(token, "a dosa under 300", {"intent": ORDER, "steps": [says("Which?")]})
    mock = {"intent": ORDER, "steps": [drafts("D0001")]}
    assert (await chat(token, "a dosa", mock, chat_id=None)).text == TOTAL.format(343)


# --- found by a second reader -------------------------------------------------------------------


async def test_a_yes_to_the_first_question_is_not_a_yes_to_the_second(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
    orders: Orders,  # noqa: F811
):
    """The second question went to another tab, or the answer with it never arrived."""
    shown = (await previewed(chat, token, 6)).of("preview")[0]["preview"]
    r = await rest(
        token, "POST", "/api/v1/orders", json={"confirmation_id": shown["confirmation_id"]}
    )
    assert r.json()["error"]["code"] == "budget_ack_required"
    t = await chat(token, "yes")
    assert [p["stage"] for p in t.of("preview")] == ["confirm_again"] and not t.of("order")
    assert await orders(token) == []
    assert (await chat(token, "yes")).of("order") and len(await orders(token)) == 1


async def test_an_order_confirmed_late_keeps_what_was_asked_since(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    shown = (await previewed(chat, token)).of("preview")[0]["preview"]
    asks = {"intent": {**ORDER, "dish": "upma"}, "steps": [{"text": "Upma?", "pause_seconds": 2}]}
    writing = asyncio.ensure_future(chat(token, "and then an upma, no tree nuts", asks))
    await asyncio.sleep(1)
    r = await rest(
        token, "POST", "/api/v1/orders", json={"confirmation_id": shown["confirmation_id"]}
    )
    order_id = r.json()["order"]["order_id"]
    r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id})
    assert r.status_code == 200
    await writing
    steps = [drafts("D0004"), says("That one has nuts.")]
    t = await chat(token, "you choose", {"intent": VAGUE, "steps": steps})
    assert errors(t) == ["not_as_asked"] and t.of("preview") == []


async def test_a_limit_for_each_dish_holds_in_the_chat(chat: Chat, token: str):  # noqa: F811
    asked = {**ORDER, "dish": "dosas", "quantity": 3}
    steps = [drafts("D0001"), says("That one is ₹343.")]
    t = await chat(token, "3 dosas under 200 each", {"intent": asked, "steps": steps})
    assert errors(t) == ["not_as_asked"] and t.of("preview") == []


async def test_a_very_long_number_is_not_an_error(chat: Chat, token: str):  # noqa: F811
    asked = {"intent": ORDER, "steps": [says("Which dosa?")]}
    t = await chat(token, "dosa ₹" + "9" * 400, asked)
    assert t.text == "Which dosa?" and not t.of("error")


@pytest.mark.usefixtures("genie_loopback", "allow_mock_models")
async def test_an_allergy_is_kept_when_no_model_answers(
    eval_user: Ctx, sessionmaker: async_sessionmaker[AsyncSession]
):
    def down(*_: Any, **__: Any) -> Any:
        raise ModelHTTPError(503, "down")

    text = "I'm allergic to eggs. noodles without tree nuts please"
    async with sessionmaker() as session:
        begun = await turns.begin(
            session, user_id=eval_user.user_id, chat_id="chat_x", message=text, message_id=None
        )
    played = run_turn(
        user_id=eval_user.user_id,
        chat_id="chat_x",
        turn_id=begun.turn_id,
        trace_id=begun.trace_id,
        message=text,
        now=lambda: datetime.now(UTC),
        model=FunctionModel(down),
        intent_model=FunctionModel(down),
        sessionmaker=sessionmaker,
    )
    events = [e async for e in played]
    assert [e for e in events if e["type"] == "error"]
    async with sessionmaker() as session:
        profile = await session.get(Profile, eval_user.user_id)
        turn = await session.get(ChatTurn, begun.turn_id)
    # The allergy is saved; the nuts were for this order only.
    assert profile is not None and "egg" in profile.allergens
    assert "tree_nut" not in profile.allergens
    assert turn is not None and turn.brief is not None
    assert turn.brief["avoid"] == ["egg", "tree_nut"]


# --- the cart is the user's ---------------------------------------------------------------------


async def test_a_mood_fills_no_cart(chat: Chat, token: str, rest: Any):  # noqa: F811
    """Seen live: "kuch chatpata khaane ka man hai", and a dosa in the cart nobody asked for."""
    find = {"tool_calls": [{"name": "search_restaurants", "args": {"query": "chatpata"}}]}
    steps = [find, says("Masala Dosa at Chaat Hub 1, or Pav Bhaji. Which one?")]
    t = await chat(token, "kuch chatpata khaane ka man hai", {"intent": ORDER, "steps": steps})
    assert t.tool_calls == ["search_restaurants"] and t.of("preview") == []
    assert (await rest(token, "GET", "/api/v1/cart")).json()["cart"]["lines"] == []
    # They pick one of them: now it is asked for.
    picked = {**VAGUE, "refers_to_previous": True}
    t = await chat(token, "the first one", {"intent": picked, "steps": [drafts("D0001")]})
    assert t.of("preview") and t.text == TOTAL.format(343)


async def test_the_model_has_no_way_to_add_what_was_not_asked_for(
    chat: Chat,  # noqa: F811
    token: str,  # noqa: F811
    rest: Any,  # noqa: F811
):
    asked = {"intent": ORDER, "steps": [drafts("D0001"), says("Which one would you like?")]}
    t = await chat(token, "something spicy", asked)
    assert t.of("preview") == [] and "add_to_cart" not in t.tool_calls
    assert (await rest(token, "GET", "/api/v1/cart")).json()["cart"]["lines"] == []


async def test_nor_does_a_past_order_fill_it(chat: Chat, token: str, rest: Any):  # noqa: F811
    await previewed(chat, token)
    assert (await chat(token, "yes")).of("order")
    order_id = (await rest(token, "GET", "/api/v1/orders")).json()["orders"][0]["order_id"]
    again = {"tool_calls": [{"name": "reorder", "args": {"order_id": order_id}}]}
    mood = {"intent": ORDER, "steps": [again, says("Which one?")]}
    await chat(token, "kuch chatpata khaane ka man hai", mood)
    assert (await rest(token, "GET", "/api/v1/cart")).json()["cart"]["lines"] == []
    t = await chat(token, "same as last time", {"intent": ORDER, "steps": [again, says("Done.")]})
    assert "reorder" in t.tool_calls
    assert len((await rest(token, "GET", "/api/v1/cart")).json()["cart"]["lines"]) == 1


# --- stopping a reply ---------------------------------------------------------------------------


async def test_a_reply_can_be_stopped(chat: Chat, token: str, rest: Any):  # noqa: F811
    steps = [{"text": "Let me think about that for a while. Done.", "pause_seconds": 20}]
    writing = asyncio.ensure_future(chat(token, "a dosa", {"intent": ORDER, "steps": steps}))
    await asyncio.sleep(1.5)
    started = asyncio.get_running_loop().time()
    r = await rest(token, "POST", "/api/chat/stop", json={})
    assert r.status_code == 200 and r.json() == {"ok": True}
    t = await writing
    assert asyncio.get_running_loop().time() - started < 5
    assert [n["code"] for n in t.of("notice")] == ["stopped"] and not t.of("error")
    # It is kept as it was told, and the next message goes straight through.
    stored = (await rest(token, "GET", "/api/chat")).json()["turns"][-1]
    assert stored["status"] == "done" and stored["parts"][-2]["code"] == "stopped"
    t = await chat(
        token, "thanks", {"intent": {**VAGUE, "kind": "smalltalk"}, "steps": [says("Hi!")]}
    )
    assert t.text == "Hi!"


async def test_stopping_when_nothing_is_running_is_fine(chat: Chat, token: str, rest: Any):  # noqa: F811
    assert (await rest(token, "POST", "/api/chat/stop", json={})).json() == {"ok": True}
    await chat(token, "thanks", {"intent": {**VAGUE, "kind": "smalltalk"}, "steps": [says("Hi!")]})
    assert (await rest(token, "POST", "/api/chat/stop", json={})).json() == {"ok": True}
    r = await rest(token, "POST", "/api/chat/stop", json={"chat_id": "chat_someone_elses"})
    assert r.status_code == 404


async def test_an_order_being_placed_is_not_stopped(monkeypatch: pytest.MonkeyPatch):
    from twiggy.genie import agent

    class Placing:
        placing, stopped, over = True, False, False

    task = asyncio.ensure_future(asyncio.sleep(0.05))
    monkeypatch.setitem(agent._running, "turn_1", (Placing(), task))  # pyright: ignore
    assert agent.stop_turn("turn_1") == "placing"
    await task  # not cancelled
    assert agent.stop_turn("turn_2") == "elsewhere"


async def test_two_of_those_with_nothing_before_it_is_asked_about(chat: Chat, token: str):  # noqa: F811
    """Seen with a real model: it read "those" as a dish, so the question was left to chance."""
    misread = {**ORDER, "has_target": True, "refers_to_previous": False, "quantity": 2}
    t = await chat(token, "I'll take two of those.", {"intent": misread, "steps": [says("Which?")]})
    assert t.of("clarify")[0]["question"].startswith("What would you like two of?")
    assert t.tool_calls == [] and t.of("preview") == []
