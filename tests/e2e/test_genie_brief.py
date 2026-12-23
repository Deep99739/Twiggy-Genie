"""What the user asked for holds for the whole chat, whatever the model does with it, and an
order takes one step of the model's."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.test_chat import (  # noqa: F401  (fixtures)
    ORDER,
    Chat,
    Orders,
    chat,
    drafts,
    orders,
    rest,
    token,
)
from twiggy.db.models import ChatTurn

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
    await chat(token, ask, {"intent": ORDER, "steps": [closed]})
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
    await chat(token, "a dosa under 300", {"intent": ORDER, "steps": []}, expect_error=True)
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
