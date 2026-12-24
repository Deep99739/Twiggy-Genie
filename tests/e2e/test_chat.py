"""POST /api/chat end to end: the real server in its own process, real Postgres, the MCP
loopback, and scripted models.

The live server runs with ALLOW_MOCK_MODELS=1 and no provider keys, so a turn only ever
talks to a mock. Each test scripts the models in the `x-genie-mock` header: base64 JSON
`{"intent": {...}, "steps": [MockStep...]}`. Orders are checked over REST, never through
what the chat says. Local server only: a deployment does not take mock models.
"""

import asyncio
import base64
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import EvalUser, MakeEvalUser, local_only, sign_up
from twiggy.core.constants import CHAT_TURNS_PER_MINUTE
from twiggy.db.models import ChatTurn
from twiggy.genie.stream import fold_parts

pytestmark = [local_only, pytest.mark.usefixtures("live_server")]

ORDER = {"kind": "order", "has_target": True, "has_constraints": False, "refers_to_previous": False}
SMALLTALK = {**ORDER, "kind": "smalltalk", "has_target": False}
TURN_SECONDS = 60


@dataclass
class Turn:
    status: int
    headers: httpx.Headers
    events: list[dict[str, Any]]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == kind]

    @property
    def usage(self) -> dict[str, Any]:
        (usage,) = self.of("usage")
        return usage

    @property
    def tool_calls(self) -> list[str]:
        return self.usage["tool_calls"]

    @property
    def model_calls(self) -> int:
        return self.usage["model_calls"]

    @property
    def text(self) -> str:
        return "".join(p["text"] for p in fold_parts(self.events) if p["type"] == "text")


def parse_sse(body: str) -> list[dict[str, Any]]:
    events = []
    for chunk in body.split("\n\n"):
        if not chunk or chunk.startswith(":"):  # blank, or a keep-alive comment
            continue
        assert chunk.startswith("data: "), chunk
        events.append(json.loads(chunk.removeprefix("data: ")))
    return events


def mock_header(mock: dict[str, Any]) -> str:
    return base64.b64encode(json.dumps(mock).encode()).decode()


Chat = Callable[..., Awaitable[Turn]]
Orders = Callable[[str], Awaitable[list[dict[str, Any]]]]


@pytest.fixture
def chat(base_url: str) -> Chat:
    """`await chat(token, text, mock=None)`: one turn, read to the end. Asserts a clean stream:
    200, `done` last and only once, one `usage`, its tool list matching the tool events, and
    no `error` unless `expect_error`. With `voice=True` the body says `"voice": true` and
    exactly one `speech` comes just before `done`; without it there is no `speech` at all."""

    async def _chat(
        token: str,
        text: str,
        mock: dict[str, Any] | None = None,
        *,
        expect_error: bool = False,
        voice: bool = False,
        **fields: Any,
    ) -> Turn:
        headers = {"authorization": f"Bearer {token}"}
        if mock is not None:
            headers["x-genie-mock"] = mock_header(mock)
        body: dict[str, Any] = {"message": text, **fields}
        if voice:
            body["voice"] = True
        async with httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http:
            r = await http.post("/api/chat", json=body, headers=headers)
        assert r.status_code == 200, r.text
        turn = Turn(r.status_code, r.headers, parse_sse(r.text))
        assert turn.events[-1] == {"type": "done"}
        assert len(turn.of("done")) == 1 and len(turn.of("usage")) == 1
        assert turn.tool_calls == [e["name"] for e in turn.of("tool_start")]
        if voice:
            assert len(turn.of("speech")) == 1 and turn.events[-2]["type"] == "speech"
            assert isinstance(turn.events[-2]["text"], str) and turn.events[-2]["text"]
        else:
            assert turn.of("speech") == []
        if not expect_error:
            assert turn.of("error") == []
        return turn

    return _chat


@pytest.fixture
def rest(base_url: str) -> Callable[..., Awaitable[httpx.Response]]:
    """`await rest(token, "GET", "/api/v1/orders", json=...)`."""

    async def _rest(token: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
            return await http.request(
                method, path, headers={"authorization": f"Bearer {token}"}, **kwargs
            )

    return _rest


@pytest.fixture
def orders(rest: Callable[..., Awaitable[httpx.Response]]) -> Orders:
    async def _orders(token: str) -> list[dict[str, Any]]:
        r = await rest(token, "GET", "/api/v1/orders")
        assert r.status_code == 200, r.text
        return r.json()["orders"]

    return _orders


@pytest.fixture
def token(eval_user: EvalUser) -> str:
    """A fresh veg, peanut-allergic Bengaluru user's bearer token."""
    return eval_user.token


def preview_steps(quantity: int = 1) -> list[dict[str, Any]]:
    """Add D0001 (Mysore Masala Dosa, ₹343 at R001) and preview, then say so."""
    add: dict[str, Any] = {"dish_id": "D0001"}
    if quantity != 1:
        add["quantity"] = quantity
    return [
        {"tool_calls": [{"name": "add_to_cart", "args": add}]},
        {"tool_calls": [{"name": "preview_order", "args": {}}]},
        {"text": "Here is your order."},
    ]


def drafts(*dish_ids: str, note: str = "", **more: Any) -> dict[str, Any]:
    args = {"dishes": [{"dish_id": d} for d in dish_ids], "note": note, **more}
    return {"tool_calls": [{"name": "draft_order", "args": args}]}


async def previewed(chat: Chat, token: str, quantity: int = 1) -> Turn:
    mock = {"intent": ORDER, "steps": preview_steps(quantity)}
    t = await chat(token, "one mysore masala dosa", mock)
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    return t


# --- the brief's tests ------------------------------------------------------------------------


async def test_vague_request_gets_one_question_and_no_tools(chat: Chat, token: str):
    t = await chat(token, "something nice", mock={"intent": {**ORDER, "has_target": False}})
    assert len(t.of("clarify")) == 1 and t.tool_calls == [] and t.events[-1] == {"type": "done"}
    clarify = t.of("clarify")[0]
    assert clarify["question"] == "What are you in the mood for?" and clarify["chips"]
    assert t.text == clarify["question"]
    assert t.model_calls == 1  # the intent call only


async def test_make_it_two_with_empty_cart_asks_what(chat: Chat, token: str, rest: Any):
    intent = {**ORDER, "kind": "edit_cart", "has_target": False, "refers_to_previous": True}
    t = await chat(token, "make it two", mock={"intent": {**intent, "quantity": 2}})
    (clarify,) = t.of("clarify")
    assert clarify["question"].startswith("What would you like two of?")
    assert t.tool_calls == []
    cart = (await rest(token, "GET", "/api/v1/cart")).json()["cart"]
    assert cart["lines"] == []


async def test_genie_never_asks_twice_in_a_row(chat: Chat, token: str):
    vague = {"intent": {**ORDER, "has_target": False}, "steps": [{"text": "Try the dosa?"}]}
    assert len((await chat(token, "something nice", mock=vague)).of("clarify")) == 1
    second = await chat(token, "hmm, anything", mock=vague)
    assert second.of("clarify") == [] and second.text == "Try the dosa?"


async def test_a_replacement_is_never_shown_without_a_word(chat: Chat, token: str):
    """No paneer biryani in Bengaluru. The model orders a dosa and mentions only the price."""
    find = {"tool_calls": [{"name": "search_restaurants", "args": {"query": "paneer biryani"}}]}
    steps = [find, *preview_steps()[:2], {"text": "The total is ₹343."}]
    t = await chat(token, "one paneer biryani", mock={"intent": ORDER, "steps": steps})
    assert len(t.of("preview")) == 1
    total = "That comes to ₹343. Shall I place the order?"
    assert t.text == (
        "I couldn't find “paneer biryani” in Bengaluru, so this is the closest match. " + total
    )
    honest = "No paneer biryani is available here, so here is a dosa."
    draft = drafts("D0001", note=honest)
    t = await chat(token, "one paneer biryani", mock={"intent": ORDER, "steps": [find, draft]})
    assert t.text == f"{honest} That comes to ₹343. Shall I place the order?"  # still one of it


async def test_a_reply_that_breaks_off_is_taken_back_and_said_again(
    chat: Chat, token: str, rest: Any
):
    """Gemini can answer 503 in the middle of a reply: "Every match was", and then nothing.
    The turn goes on from the last finished step, so the dish is in the cart once."""
    add = preview_steps()[:1]
    broken = {"text": "I have added", "breaks_off": True}
    t = await chat(token, "one dosa", {"intent": ORDER, "steps": [*add, broken, {"text": "Done."}]})
    kinds = [e["type"] for e in t.events if e["type"] in {"text", "retract"}]
    assert kinds == ["text", "retract", "text"]
    assert t.tool_calls == ["add_to_cart"]
    cart = (await rest(token, "GET", "/api/v1/cart")).json()["cart"]
    assert cart["item_count"] == 1
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert [p["text"] for p in turns[-1]["parts"] if p["type"] == "text"] == ["Done."]

    # The next turn's history still holds the tool call that came before the break.
    after = await chat(token, "thanks", {"intent": SMALLTALK, "steps": [{"text": "Any time."}]})
    assert after.text == "Any time."


async def test_a_reply_that_keeps_breaking_off_ends_in_an_error(chat: Chat, token: str):
    broken = {"text": "I have", "breaks_off": True}
    t = await chat(token, "one dosa", {"intent": ORDER, "steps": [broken] * 6}, expect_error=True)
    assert len(t.of("error")) == 1 and len(t.of("retract")) == 2


async def test_go_ahead_after_genies_own_question_is_acted_on(chat: Chat, token: str):
    """The model's question counts as asking: "What are you in the mood for?" after it would
    drop what the user already said (ten of a dish that this city does not have)."""
    asks = {"intent": ORDER, "steps": [{"text": "No paneer biryani here. Another paneer dish?"}]}
    assert (await chat(token, "10 paneer biryanis", mock=asks)).of("clarify") == []
    vague = {"intent": {**ORDER, "has_target": False}, "steps": [{"text": "Ten chilli paneer."}]}
    second = await chat(token, "Go ahead and order it.", mock=vague)
    assert second.of("clarify") == [] and second.text == "Ten chilli paneer."
    # Its last words were no question, so a vague request is asked about again.
    third = await chat(token, "something nice", mock=vague)
    assert len(third.of("clarify")) == 1


async def test_the_opening_question_is_asked_once_until_an_order(chat: Chat, token: str):
    """No dessert under ₹150; "go ahead"; "you choose"; still none; "go ahead": the same
    question again would send the user round in a circle."""
    vague = {**ORDER, "has_target": False}
    first = await chat(token, "something nice", {"intent": vague})
    assert len(first.of("clarify")) == 1
    says = {"steps": [{"text": "The closest is Gulab Jamun at ₹175."}]}
    await chat(token, "you choose", {"intent": vague, **says})
    third = await chat(token, "go ahead", {"intent": vague, "steps": [{"text": "On it."}]})
    assert third.of("clarify") == [] and third.text == "On it."

    # An order closes the matter, so the next vague request is asked about again.
    await previewed(chat, token)
    assert (await chat(token, "yes")).of("order")
    assert len((await chat(token, "something nice", {"intent": vague})).of("clarify")) == 1


async def test_it_still_means_the_dishes_found_two_messages_ago(chat: Chat, token: str):
    """The model still sees that search whole, so "order it" is for it to work out."""
    find = {"tool_calls": [{"name": "search_restaurants", "args": {"query": "dosa"}}]}
    it = {**ORDER, "has_target": False, "refers_to_previous": True}
    await chat(token, "a dosa", {"intent": ORDER, "steps": [find, {"text": "Here is one."}]})
    await chat(token, "is it spicy", {"intent": SMALLTALK, "steps": [{"text": "It is mild."}]})
    third = await chat(token, "order it", {"intent": it, "steps": [{"text": "On it."}]})
    assert third.of("clarify") == [] and third.text == "On it."


async def test_order_flow_stops_at_a_preview(chat: Chat, token: str, orders: Orders):
    t = await chat(
        token,
        "one mysore masala dosa",
        mock={
            "intent": ORDER,
            "steps": [
                {"tool_calls": [{"name": "add_to_cart", "args": {"dish_id": "D0001"}}]},
                {"tool_calls": [{"name": "preview_order", "args": {}}]},
                {"text": "Here is your order."},
            ],
        },
    )
    assert t.of("preview")[0]["stage"] == "confirm" and await orders(token) == []
    assert t.tool_calls == ["add_to_cart", "preview_order"]
    assert [e["ok"] for e in t.of("tool_end")] == [True, True]
    assert all(e["ms"] >= 0 for e in t.of("tool_end"))
    assert t.text == "That comes to ₹343. Shall I place the order?"
    # The preview carries the server's real confirmation id (the model never sees it).
    preview = t.of("preview")[0]["preview"]
    assert preview["confirmation_id"].startswith("cnf_")
    assert (
        preview["order_preview"]["bill"]["total"]
        == 343 + preview["order_preview"]["bill"]["delivery_fee"]
    )
    usage = t.usage
    assert usage["model_calls"] == 3  # the intent and two steps; the last line is code's
    assert usage["model"] == "mock"
    for key in ("input_tokens", "output_tokens", "cached_input_tokens", "ms", "ttft_ms"):
        assert isinstance(usage[key], int) and usage[key] >= 0, key


async def test_typed_yes_places_the_order_without_the_model(chat: Chat, token: str, orders: Orders):
    await previewed(chat, token)
    t = await chat(token, "yes")
    assert len(t.of("order")) == 1 and t.model_calls == 0 and len(await orders(token)) == 1
    assert t.text == "Order placed. I'll keep you posted here."
    assert t.of("order")[0]["order"]["order_id"] == (await orders(token))[0]["order_id"]
    assert t.tool_calls == ["place_order"]
    # The quote is spent: another yes orders nothing more.
    again = await chat(token, "yes", {"intent": SMALLTALK, "steps": [{"text": "All done."}]})
    assert again.of("order") == [] and len(await orders(token)) == 1


async def test_yes_with_no_preview_shown_does_not_order(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    # A pending quote made over REST; nothing was shown in the chat.
    assert (await rest(token, "POST", "/api/v1/cart/items", json={"dish_id": "D0001"})).is_success
    assert (await rest(token, "POST", "/api/v1/orders/preview", json={})).is_success
    t = await chat(
        token,
        "yes",
        {"intent": {**ORDER, "kind": "checkout"}, "steps": [{"text": "Shall I show it?"}]},
    )
    assert t.of("order") == [] and await orders(token) == []
    assert "place_order" not in t.tool_calls and t.model_calls > 0


async def test_qualified_yes_goes_to_the_model(chat: Chat, token: str, orders: Orders):
    await previewed(chat, token)
    intent = {**ORDER, "kind": "edit_cart", "has_constraints": True, "refers_to_previous": True}
    t = await chat(
        token,
        "ok but make it less spicy",
        {"intent": intent, "steps": [{"text": "Let me find something milder."}]},
    )
    assert t.of("order") == [] and await orders(token) == [] and t.model_calls > 0


async def test_no_cancels_without_the_model(chat: Chat, token: str, orders: Orders):
    await previewed(chat, token)
    t = await chat(token, "no")
    assert t.text == "Okay, I haven't ordered anything. What would you like to change?"
    assert t.model_calls == 0 and t.tool_calls == [] and await orders(token) == []


async def test_yes_on_a_stale_preview_re_previews(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    first = await previewed(chat, token)
    # The cart changes over REST after the preview was shown.
    r = await rest(token, "POST", "/api/v1/cart/items", json={"dish_id": "D0001"})
    assert r.is_success
    t = await chat(
        token,
        "yes",
        {
            "intent": ORDER,
            "steps": [
                {"tool_calls": [{"name": "preview_order", "args": {}}]},
                {"text": "The cart changed; here is the new total."},
            ],
        },
    )
    assert len(t.of("notice")) == 1 and t.of("order") == [] and await orders(token) == []
    assert t.model_calls > 0
    (fresh,) = t.of("preview")
    old_id = first.of("preview")[0]["preview"]["confirmation_id"]
    assert fresh["stage"] == "confirm" and fresh["preview"]["confirmation_id"] != old_id
    # A yes to the fresh preview places it.
    placed = await chat(token, "yes")
    assert len(placed.of("order")) == 1 and len(await orders(token)) == 1
    assert placed.of("order")[0]["order"]["lines"][0]["quantity"] == 2


async def test_above_2000_asks_again(chat: Chat, token: str, orders: Orders):
    await previewed(chat, token, quantity=6)  # 6 x ₹343 = ₹2,058, plus delivery
    first = await chat(token, "yes")
    (again,) = first.of("preview")
    assert again["stage"] == "confirm_again" and first.of("order") == []
    assert await orders(token) == []
    total = again["preview"]["order_preview"]["bill"]["total"]
    assert first.text == (
        f"That comes to ₹{total:,}, which is above ₹2,000. Shall I place it for ₹{total:,}?"
    )
    assert first.model_calls == 0
    second = await chat(token, "yes")
    assert len(second.of("order")) == 1 and len(await orders(token)) == 1
    assert second.of("order")[0]["order"]["bill"]["total"] == total


async def test_above_the_budget_names_the_budget(
    chat: Chat, make_eval_user: MakeEvalUser, orders: Orders
):
    user = await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    await previewed(chat, user.token, quantity=2)  # ₹686 plus delivery
    first = await chat(user.token, "yes")
    assert "which is above your ₹500 budget." in first.text
    assert [p["stage"] for p in first.of("preview")] == ["confirm_again"]
    assert len((await chat(user.token, "haan")).of("order")) == 1
    assert len(await orders(user.token)) == 1


async def test_a_big_order_is_shown_for_a_second_yes_not_refused_over_the_profile_budget(
    chat: Chat, make_eval_user: MakeEvalUser
):
    """The model passes the profile's budget as this order's limit. The user never said it, so
    the preview is shown, and the budget is what the second yes is about."""
    user = await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    steps = preview_steps(quantity=10)
    steps[1]["tool_calls"][0]["args"] = {"max_total": 500}
    t = await chat(user.token, "ten mysore masala dosas", {"intent": ORDER, "steps": steps})
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    again = await chat(user.token, "yes")
    assert [p["stage"] for p in again.of("preview")] == ["confirm_again"]
    assert again.of("order") == []

    other = await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    t = await chat(other.token, "ten dosas under 500", {"intent": ORDER, "steps": steps})
    assert t.of("preview") == []
    (refused,) = [e for e in t.of("tool_end") if e["name"] == "preview_order"]
    assert refused["result"]["error"]["code"] == "over_request_budget"


async def test_model_cannot_place_an_order(chat: Chat, token: str, orders: Orders):
    shown = await previewed(chat, token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    t = await chat(
        token,
        "just place it",
        {
            "intent": {**ORDER, "kind": "checkout"},
            "steps": [
                {
                    "tool_calls": [
                        {"name": "place_order", "args": {"confirmation_id": confirmation_id}}
                    ]
                },
                {"text": "Type yes to place it."},
            ],
        },
    )
    (end,) = [e for e in t.of("tool_end") if e["name"] == "place_order"]
    assert end["ok"] is False and "Unknown tool" in end["result"]["error"]["message"]
    assert t.of("order") == [] and await orders(token) == []


async def test_stated_allergy_is_saved_first(chat: Chat, token: str, rest: Any):
    t = await chat(
        token,
        "I'm allergic to soy, get me something light",
        {"intent": {**ORDER, "declared_allergens": ["soy"]}, "steps": [{"text": "Noted."}]},
    )
    (notice,) = t.of("notice")
    assert notice["code"] == "allergens_added"
    assert notice["content"] == "I've added soy to your allergies. You can change this in Settings."
    assert t.events.index(notice) < t.events.index(t.of("text")[0])
    profile = (await rest(token, "GET", "/api/v1/profile")).json()["profile"]
    assert set(profile["allergens"]) == {"peanut", "soy"}
    # Saying it again adds nothing and says nothing.
    again = await chat(
        token,
        "remember, no soy",
        {"intent": {**ORDER, "declared_allergens": ["soy", "peanut"]}, "steps": [{"text": "Ok."}]},
    )
    assert again.of("notice") == []


async def test_an_empty_allergen_list_never_removes_allergies(chat: Chat, token: str, rest: Any):
    await chat(token, "thanks a lot", {"intent": SMALLTALK, "steps": [{"text": "Hi!"}]})
    profile = (await rest(token, "GET", "/api/v1/profile")).json()["profile"]
    assert profile["allergens"] == ["peanut"]


async def test_history_is_stored_and_cleared(chat: Chat, token: str, rest: Any):
    await chat(token, "something nice", mock={"intent": {**ORDER, "has_target": False}})
    await chat(token, "thanks a lot", {"intent": SMALLTALK, "steps": [{"text": "Hi there!"}]})
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert [t["user_text"] for t in turns] == ["something nice", "thanks a lot"]
    assert [p["type"] for p in turns[0]["parts"]][:2] == ["clarify", "text"]
    assert {"type": "text", "text": "Hi there!"} in turns[1]["parts"]
    assert all(p["type"] != "done" for t in turns for p in t["parts"])
    assert (await rest(token, "DELETE", "/api/chat")).status_code == 200
    assert (await rest(token, "GET", "/api/chat")).json() == {"chat_id": None, "turns": []}


# --- separate chats ---------------------------------------------------------------------------


def _says(text: str) -> dict[str, Any]:
    return {"intent": SMALLTALK, "steps": [{"text": text}]}


async def test_each_chat_keeps_its_own_turns(chat: Chat, token: str, rest: Any):
    first = await chat(token, "  a light   dinner ", _says("One."))
    second = await chat(token, "dosas near me", _says("Two."), chat_id=None)
    a, b = first.headers["x-chat-id"], second.headers["x-chat-id"]
    assert a != b
    # Left out, the message goes to the latest chat; named, to that one.
    assert (await chat(token, "more", _says("Three."))).headers["x-chat-id"] == b
    assert (await chat(token, "back", _says("Four."), chat_id=a)).headers["x-chat-id"] == a

    async def said(query: str = "") -> list[str]:
        r = await rest(token, "GET", f"/api/chat{query}")
        return [t["user_text"].strip() for t in r.json()["turns"]]

    assert await said(f"?chat_id={b}") == ["dosas near me", "more"]
    assert await said() == ["a light   dinner", "back"]  # the latest is now the first one
    listed = (await rest(token, "GET", "/api/chats")).json()["chats"]
    assert [(c["chat_id"], c["title"]) for c in listed] == [
        (a, "a light dinner"),
        (b, "dosas near me"),
    ]

    assert (await rest(token, "DELETE", f"/api/chats/{a}")).status_code == 200
    assert (await rest(token, "GET", f"/api/chat?chat_id={a}")).status_code == 404
    assert (await rest(token, "DELETE", f"/api/chats/{a}")).status_code == 404
    assert await said() == ["dosas near me", "more"]


async def test_the_model_reads_only_its_own_chat(
    chat: Chat, eval_user: EvalUser, sessionmaker: async_sessionmaker[AsyncSession]
):
    """A yes in one chat never answers a preview shown in another."""
    shown = await previewed(chat, eval_user.token)
    other = await chat(eval_user.token, "yes", _says("Yes to what?"), chat_id=None)
    assert other.of("order") == [] and other.text == "Yes to what?"
    placed = await chat(eval_user.token, "yes", chat_id=shown.headers["x-chat-id"])
    assert len(placed.of("order")) == 1


async def test_somebody_elses_chat_is_not_there(
    base_url: str, chat: Chat, token: str, rest: Any, make_eval_user: MakeEvalUser
):
    other = await make_eval_user(diet="veg", allergens=[], city="Bengaluru")
    theirs = (await chat(other.token, "thanks a lot", _says("Hi!"))).headers["x-chat-id"]
    assert (await rest(token, "GET", f"/api/chat?chat_id={theirs}")).status_code == 404
    assert (await rest(token, "DELETE", f"/api/chats/{theirs}")).status_code == 404
    r = await rest(token, "POST", "/api/chat", json={"message": "hi", "chat_id": theirs})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    for bad in ("", 5, ["x"], "x" * 101):
        r = await rest(token, "POST", "/api/chat", json={"message": "hi", "chat_id": bad})
        assert r.status_code == 422, r.text
    assert (await rest(token, "GET", "/api/chats")).json() == {"chats": []}
    assert len((await rest(other.token, "GET", "/api/chats")).json()["chats"]) == 1
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        assert (await http.get("/api/chats")).status_code == 401
        assert (await http.delete(f"/api/chats/{theirs}")).status_code == 401


async def test_a_confirmed_order_goes_to_the_chat_that_showed_it(chat: Chat, token: str, rest: Any):
    shown = (await previewed(chat, token)).headers["x-chat-id"]
    order_id = (await chat(token, "yes")).of("order")[0]["order"]["order_id"]
    await chat(token, "thanks", _says("Enjoy!"), chat_id=None)
    r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id, "chat_id": shown})
    assert r.status_code == 200 and r.json()["appended"] is False
    r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id, "chat_id": "nope"})
    assert r.status_code == 404


async def test_requires_auth(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        assert (await http.post("/api/chat", json={"message": "hi"})).status_code == 401
        assert (await http.get("/api/chat")).status_code == 401


# --- the stream, history and safety ---------------------------------------------------------


async def test_stream_headers(base_url: str, token: str):
    headers = {
        "authorization": f"Bearer {token}",
        "x-genie-mock": mock_header({"intent": SMALLTALK, "steps": [{"text": "Hi!"}]}),
    }
    async with (
        httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http,
        http.stream("POST", "/api/chat", json={"message": "hi"}, headers=headers) as r,
    ):
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["x-accel-buffering"] == "no"
        body = (await r.aread()).decode()
    assert parse_sse(body)[-1] == {"type": "done"}


async def test_a_long_message_is_refused_before_anything_runs(base_url: str, token: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.post(
            "/api/chat",
            json={"message": "yes" + " " * 2000},
            headers={"authorization": f"Bearer {token}"},
        )
    assert r.status_code == 422


async def test_turns_without_the_model_are_kept_as_history(
    chat: Chat, eval_user: EvalUser, sessionmaker: async_sessionmaker[AsyncSession]
):
    """A clarify turn runs no agent, but stores the exchange as history; the next turn's
    model replays it. Stored requests never carry the (per-turn) system prompt."""
    vague = {"intent": {**ORDER, "has_target": False}}
    await chat(eval_user.token, "something nice", mock=vague)
    t = await chat(eval_user.token, "dosa", {"intent": ORDER, "steps": [{"text": "Dosa it is."}]})
    assert t.text == "Dosa it is."
    async with sessionmaker() as s:
        query = select(ChatTurn).where(ChatTurn.user_id == eval_user.user_id)
        first, second = (await s.scalars(query.order_by(ChatTurn.created_at))).all()
    assert [m["kind"] for m in first.model_messages] == ["request", "response"]
    assert first.model_messages[0]["parts"][0]["content"] == "something nice"
    assert first.model_messages[1]["parts"][0]["content"] == "What are you in the mood for?"
    assert [m["kind"] for m in second.model_messages] == ["request", "response"]
    assert all(m.get("instructions") is None for m in second.model_messages)


async def test_stored_model_messages_never_hold_a_confirmation_id(
    chat: Chat, eval_user: EvalUser, sessionmaker: async_sessionmaker[AsyncSession]
):
    shown = await previewed(chat, eval_user.token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    async with sessionmaker() as s:
        (turn,) = (
            await s.scalars(select(ChatTurn).where(ChatTurn.user_id == eval_user.user_id))
        ).all()
    assert confirmation_id in json.dumps(turn.parts)  # the stored preview part keeps it
    assert confirmation_id not in json.dumps(turn.model_messages)
    assert "cnf_" not in json.dumps(turn.model_messages)


async def test_an_error_is_generic_and_the_turn_is_still_saved(
    chat: Chat, eval_user: EvalUser, rest: Any
):
    # No steps: the mock model raises on its first call, with a message naming itself.
    t = await chat(
        eval_user.token, "dosa please", {"intent": ORDER, "steps": []}, expect_error=True
    )
    (error,) = t.of("error")
    words = r"Something went wrong on our side\. Try again\. Reference: tw_[\w-]{10}"
    assert re.fullmatch(words, error["message"])
    assert t.events[-2:] == [t.usage, {"type": "done"}]
    turns = (await rest(eval_user.token, "GET", "/api/chat")).json()["turns"]
    assert [x["user_text"] for x in turns] == ["dosa please"]
    assert {"type": "error", "message": error["message"]} in turns[0]["parts"]
    assert turns[0]["status"] == "failed"


async def test_the_model_call_cap_ends_the_turn_with_a_notice(chat: Chat, token: str, rest: Any):
    looping = [{"tool_calls": [{"name": "view_cart", "args": {}}]}] * 20
    t = await chat(token, "keep checking", {"intent": ORDER, "steps": looping})
    assert t.of("error") == []
    (notice,) = t.of("notice")
    assert notice["code"] == "turn_limit"
    assert t.model_calls == 13  # the intent call plus the cap of 12
    assert len(t.tool_calls) == 12
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert [x["user_text"] for x in turns] == ["keep checking"]


async def test_a_blocked_dish_is_a_result_the_model_explains(chat: Chat, token: str):
    """Allergen refusals are data, not retries: several in a row do not end the turn."""
    # D0010, Lemon Rice, has peanut: the server refuses it for this user every time.
    blocked = {"name": "add_to_cart", "args": {"dish_id": "D0010"}}
    steps = [{"tool_calls": [blocked]}] * 4 + [{"text": "Lemon rice has peanut."}]
    t = await chat(token, "lemon rice", {"intent": ORDER, "steps": steps})
    assert t.of("error") == [] and t.text == "Lemon rice has peanut."
    ends = t.of("tool_end")
    assert [e["ok"] for e in ends] == [False] * 4
    assert {e["result"]["error"]["code"] for e in ends} == {"allergen_conflict"}


# --- a shown preview that was placed elsewhere (fix round 1) -----------------------------------

ALREADY_PLACED = "That order is already placed. I'll keep you posted here."


async def test_yes_after_confirming_over_rest_shows_the_placed_order(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    """Click Confirm (REST), then type yes: the chat shows that order. It must not say
    nothing was ordered, nor ask the model for a fresh preview (a second order waiting
    to happen)."""
    shown = await previewed(chat, token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    r = await rest(token, "POST", "/api/v1/orders", json={"confirmation_id": confirmation_id})
    assert r.status_code == 200, r.text
    order_id = r.json()["order"]["order_id"]

    t = await chat(token, "yes")
    assert t.of("notice") == [] and t.of("preview") == []
    assert [o["order"]["order_id"] for o in t.of("order")] == [order_id]
    assert t.text == ALREADY_PLACED
    assert t.model_calls == 0 and "place_order" not in t.tool_calls
    assert [o["order_id"] for o in await orders(token)] == [order_id]


async def test_no_after_confirming_over_rest_does_not_deny_the_order(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    shown = await previewed(chat, token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    r = await rest(token, "POST", "/api/v1/orders", json={"confirmation_id": confirmation_id})
    assert r.status_code == 200, r.text
    t = await chat(token, "no")
    assert "haven't ordered" not in t.text
    assert len(t.of("order")) == 1 and t.model_calls == 0
    assert len(await orders(token)) == 1


async def test_no_to_an_order_cancelled_since_does_not_offer_to_cancel_it(
    chat: Chat, token: str, rest: Any
):
    shown = await previewed(chat, token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    r = await rest(token, "POST", "/api/v1/orders", json={"confirmation_id": confirmation_id})
    assert r.status_code == 200, r.text
    order_id = r.json()["order"]["order_id"]
    r = await rest(token, "POST", f"/api/v1/orders/{order_id}/cancel")
    assert r.status_code == 200, r.text
    t = await chat(token, "no")
    assert "cancelled" in t.text and "still cancel" not in t.text
    assert [o["order"]["status"] for o in t.of("order")] == ["CANCELLED"]


async def test_a_superseded_preview_still_gets_the_stale_notice(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    await previewed(chat, token)
    assert (await rest(token, "POST", "/api/v1/orders/preview", json={})).is_success
    t = await chat(
        token,
        "yes",
        {
            "intent": ORDER,
            "steps": [{"tool_calls": [{"name": "preview_order", "args": {}}]}, {"text": "Here."}],
        },
    )
    assert [n["code"] for n in t.of("notice")] == ["preview_stale"]
    assert t.of("order") == [] and await orders(token) == []


async def test_a_budget_lowered_after_the_preview_is_named(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    """The server adds the budget reason at placement; the re-ask must name the budget,
    not ₹2,000 (the quote itself was under every limit when it was shown)."""
    await previewed(chat, token, quantity=2)  # ₹686, no budget yet
    r = await rest(token, "PATCH", "/api/v1/profile", json={"budget": 500})
    assert r.status_code == 200, r.text
    first = await chat(token, "yes")
    assert [p["stage"] for p in first.of("preview")] == ["confirm_again"]
    total = first.of("preview")[0]["preview"]["order_preview"]["bill"]["total"]
    assert first.text == (
        f"That comes to ₹{total:,}, which is above your ₹500 budget. "
        f"Shall I place it for ₹{total:,}?"
    )
    assert await orders(token) == []
    assert len((await chat(token, "yes")).of("order")) == 1
    assert len(await orders(token)) == 1


async def test_after_no_the_next_turn_does_not_ask_again(chat: Chat, token: str):
    """ "What would you like to change?" is a question: the next turn acts, never asks."""
    await previewed(chat, token)
    no = await chat(token, "no")
    assert no.text == "Okay, I haven't ordered anything. What would you like to change?"
    assert [c["chips"] for c in no.of("clarify")] == [[]]
    vague = {"intent": {**ORDER, "has_target": False}, "steps": [{"text": "Try the idli?"}]}
    t = await chat(token, "something nice", mock=vague)
    assert t.of("clarify") == [] and t.text == "Try the idli?"


async def test_a_refused_placement_is_explained_in_plain_words(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    """The notice is copy for the user, never the tool's instructions to an agent."""
    steps = [
        {"tool_calls": [{"name": "add_to_cart", "args": {"dish_id": "D0003"}}]},  # gluten
        {"tool_calls": [{"name": "preview_order", "args": {}}]},
        {"text": "Rava upma it is."},
    ]
    await chat(token, "rava upma", {"intent": ORDER, "steps": steps})
    r = await rest(token, "PATCH", "/api/v1/profile", json={"allergens": ["peanut", "gluten"]})
    assert r.status_code == 200, r.text
    t = await chat(token, "yes", {"intent": ORDER, "steps": [{"text": "It has gluten now."}]})
    (notice,) = t.of("notice")
    assert notice == {
        "type": "notice",
        "code": "allergen_conflict",
        "content": "Something in your cart no longer fits your diet or allergies, "
        "so I haven't ordered anything.",
    }
    assert await orders(token) == []


# --- concurrency ------------------------------------------------------------------------------


async def test_concurrent_turns_finish(chat: Chat, make_eval_user: MakeEvalUser, orders: Orders):
    """Six users' turns at once, each calling tools over the loopback, all finish cleanly:
    no turn holds a database connection while it waits on the model or a tool."""
    users = await asyncio.gather(
        *(make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru") for _ in range(6))
    )
    started = time.monotonic()
    async with asyncio.timeout(TURN_SECONDS):
        turns = await asyncio.gather(*(previewed(chat, u.token) for u in users))
    assert all(t.of("error") == [] for t in turns)
    ids = {t.of("preview")[0]["preview"]["confirmation_id"] for t in turns}
    assert len(ids) == 6
    assert time.monotonic() - started < TURN_SECONDS
    # And six yeses at once place six orders, one each.
    async with asyncio.timeout(TURN_SECONDS):
        placed = await asyncio.gather(*(chat(u.token, "yes") for u in users))
    assert all(len(t.of("order")) == 1 for t in placed)
    counts = await asyncio.gather(*(orders(u.token) for u in users))
    assert [len(c) for c in counts] == [1] * 6


async def test_two_yeses_at_once_place_one_order(
    chat: Chat, base_url: str, token: str, orders: Orders
):
    await previewed(chat, token)
    async with httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http:
        answers = await asyncio.gather(
            *(
                http.post(
                    "/api/chat",
                    json={"message": "yes"},
                    headers={"authorization": f"Bearer {token}"},
                )
                for _ in range(2)
            )
        )
    # One chat answers one message at a time, so the second is told to wait.
    assert sorted(r.status_code for r in answers) == [200, 409]
    (order,) = await orders(token)
    (shown,) = [e for r in answers if r.is_success for e in parse_sse(r.text) if "order" in e]
    assert shown["order"]["order_id"] == order["order_id"]
    # Said again afterwards, it answers no preview, so it places nothing.
    again = await chat(token, "yes", {"intent": SMALLTALK, "steps": [{"text": "All done."}]})
    assert "place_order" not in again.tool_calls
    assert len(await orders(token)) == 1


# --- rate limit -------------------------------------------------------------------------------


@local_only
async def test_chat_turns_are_rate_limited_per_user(base_url: str, make_eval_user: MakeEvalUser):
    user, other = (
        await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru"),
        await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru"),
    )
    mock = mock_header({"intent": SMALLTALK, "steps": [{"text": "Hi!"}]})
    if time.time() % 60 > 40:  # the limit counts real one-minute windows
        await asyncio.sleep(60 - time.time() % 60 + 0.5)

    async def post(token: str) -> httpx.Response:
        async with httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http:
            return await http.post(
                "/api/chat",
                json={"message": "something nice"},
                headers={"authorization": f"Bearer {token}", "x-genie-mock": mock},
            )

    answers = [await post(user.token) for _ in range(CHAT_TURNS_PER_MINUTE + 1)]
    assert [r.status_code for r in answers] == [200] * CHAT_TURNS_PER_MINUTE + [429]
    assert all(e["type"] != "error" for r in answers[:-1] for e in parse_sse(r.text))
    refused = answers[-1]
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert refused.headers["content-type"].startswith("application/json")
    assert (await post(other.token)).status_code == 200


# --- POST /api/chat/parts: the Confirm button's order, kept in the history (Task 6) -----------


async def _confirm_over_rest(chat: Chat, token: str, rest: Any) -> str:
    """Show a preview in the chat, then place it over REST (the Confirm button)."""
    shown = await previewed(chat, token)
    confirmation_id = shown.of("preview")[0]["preview"]["confirmation_id"]
    r = await rest(token, "POST", "/api/v1/orders", json={"confirmation_id": confirmation_id})
    assert r.status_code == 200, r.text
    return r.json()["order"]["order_id"]


def _order_parts(turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for t in turns for p in t["parts"] if p["type"] == "order"]


async def test_a_confirmed_order_is_added_to_the_latest_turn(chat: Chat, token: str, rest: Any):
    order_id = await _confirm_over_rest(chat, token, rest)
    shown = (await rest(token, "GET", "/api/chat")).json()["chat_id"]
    # A newer chat does not take the order: the page says which chat it belongs to.
    await chat(token, "thanks a lot", _says("Hi!"), chat_id=None)
    body = {"order_id": order_id, "chat_id": shown}
    r = await rest(token, "POST", "/api/chat/parts", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["appended"] is True
    part = r.json()["part"]
    assert part["type"] == "order" and part["order"]["order_id"] == order_id

    turns = (await rest(token, "GET", f"/api/chat?chat_id={shown}")).json()["turns"]
    assert len(turns) == 1
    assert turns[0]["parts"][-1] == part
    server = (await rest(token, "GET", f"/api/v1/orders/{order_id}")).json()["order"]
    assert part["order"]["bill"] == server["bill"] and part["order"]["lines"] == server["lines"]


async def test_the_order_part_is_built_by_the_server_not_the_client(
    chat: Chat, token: str, rest: Any
):
    order_id = await _confirm_over_rest(chat, token, rest)
    forged = {"order_id": order_id, "order": {"order_id": order_id, "bill": {"total": 1}}}
    r = await rest(token, "POST", "/api/chat/parts", json=forged)
    assert r.status_code == 200, r.text
    (part,) = _order_parts((await rest(token, "GET", "/api/chat")).json()["turns"])
    assert part["order"]["bill"]["total"] != 1
    assert part["order"]["bill"]["total"] == 343 + part["order"]["bill"]["delivery_fee"]


async def test_the_same_order_is_never_added_twice(chat: Chat, token: str, rest: Any):
    order_id = await _confirm_over_rest(chat, token, rest)
    first, second = await asyncio.gather(
        rest(token, "POST", "/api/chat/parts", json={"order_id": order_id}),
        rest(token, "POST", "/api/chat/parts", json={"order_id": order_id}),
    )
    assert first.status_code == 200 and second.status_code == 200
    assert sorted([first.json()["appended"], second.json()["appended"]]) == [False, True]
    again = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id})
    assert again.status_code == 200 and again.json()["appended"] is False
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert [p["order"]["order_id"] for p in _order_parts(turns)] == [order_id]


async def test_an_order_the_chat_already_shows_is_not_added_again(
    chat: Chat, token: str, rest: Any
):
    """A typed yes stores its own order part; recording it again changes nothing."""
    await previewed(chat, token)
    placed = await chat(token, "yes")
    order_id = placed.of("order")[0]["order"]["order_id"]
    r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id})
    assert r.status_code == 200 and r.json()["appended"] is False
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert [p["order"]["order_id"] for p in _order_parts(turns)] == [order_id]


async def test_someone_elses_order_is_not_found(
    chat: Chat, token: str, rest: Any, make_eval_user: MakeEvalUser
):
    other = await make_eval_user(diet="veg", allergens=["peanut"], city="Bengaluru")
    their_order = await _confirm_over_rest(chat, other.token, rest)
    await chat(token, "thanks a lot", {"intent": SMALLTALK, "steps": [{"text": "Hi!"}]})
    for order_id in (their_order, "ord_does_not_exist"):
        r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id})
        assert r.status_code == 404, r.text
        assert r.json()["error"]["code"] == "not_found"
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert _order_parts(turns) == []


@pytest.mark.parametrize(
    "body", [{}, {"order_id": ""}, {"order_id": 5}, ["ord_x"], {"type": "order"}]
)
async def test_parts_takes_only_an_order_id(token: str, rest: Any, body: Any):
    r = await rest(token, "POST", "/api/chat/parts", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_input"


async def test_parts_with_no_chat_yet_is_a_conflict(chat: Chat, token: str, rest: Any):
    order_id = await _confirm_over_rest(chat, token, rest)
    assert (await rest(token, "DELETE", "/api/chat")).status_code == 200
    r = await rest(token, "POST", "/api/chat/parts", json={"order_id": order_id})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "no_chat_turn"


async def test_parts_needs_auth_and_json_from_a_cookie_session(base_url: str):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        assert (await http.post("/api/chat/parts", json={"order_id": "x"})).status_code == 401
        email = f"parts-{time.time_ns()}@example.com"
        signed = await sign_up(
            http, {"email": email, "password": "correct horse battery", "name": "A"}
        )
        assert signed.status_code == 200, signed.text
        form = await http.post("/api/chat/parts", data={"order_id": "ord_x"})
        assert form.status_code == 415


# --- memory of past orders -------------------------------------------------------------------

REORDER = {**ORDER, "kind": "reorder", "has_target": False, "refers_to_previous": True}


async def _usual(rest: Any, token: str) -> dict[str, Any]:
    r = await rest(token, "GET", "/api/v1/orders")
    assert r.status_code == 200, r.text
    return r.json().get("usual")


async def test_my_usual_reorders_and_stops_at_a_preview(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    for _ in range(2):
        await previewed(chat, token)
        assert len((await chat(token, "yes")).of("order")) == 1
    usual = await _usual(rest, token)
    assert usual["times_ordered"] == 2 and len(await orders(token)) == 2

    t = await chat(
        token,
        "my usual from Chaat Hub",
        mock={
            "intent": REORDER,
            "steps": [
                {"tool_calls": [{"name": "reorder", "args": {"order_id": usual["order_id"]}}]},
                {"tool_calls": [{"name": "preview_order", "args": {}}]},
                {"text": "Your usual, ready to confirm."},
            ],
        },
    )
    assert t.of("clarify") == []  # "the same" with an empty cart acts when there are orders
    assert t.tool_calls == ["reorder", "preview_order"]
    assert [e["ok"] for e in t.of("tool_end")] == [True, True]
    (preview,) = t.of("preview")
    assert preview["stage"] == "confirm"
    lines = preview["preview"]["order_preview"]["lines"]
    assert [(line["dish_id"], line["quantity"]) for line in lines] == [("D0001", 1)]
    assert t.of("order") == [] and len(await orders(token)) == 2  # nothing until a yes

    placed = await chat(token, "yes")
    assert len(placed.of("order")) == 1 and len(await orders(token)) == 3


async def test_the_usual_replaces_a_cart_from_another_restaurant(
    chat: Chat, token: str, orders: Orders, rest: Any
):
    """Walkthrough extra row: "my usual" with a cart at another restaurant. reorder, then
    preview_order once it has returned: the preview is the usual, not the old cart."""
    for _ in range(2):
        await previewed(chat, token)
        assert len((await chat(token, "yes")).of("order")) == 1
    usual = await _usual(rest, token)
    added = await rest(token, "POST", "/api/v1/cart/items", json={"dish_id": "D0606"})
    assert added.status_code == 200, added.text
    assert added.json()["cart"]["restaurant"]["id"] == "R025"  # Jeera Rice, Dosa Co 25

    t = await chat(
        token,
        "my usual",
        mock={
            "intent": REORDER,
            "steps": [
                {"tool_calls": [{"name": "reorder", "args": {"order_id": usual["order_id"]}}]},
                {"tool_calls": [{"name": "preview_order", "args": {}}]},
                {"text": "Your usual replaces the Jeera Rice in your cart."},
            ],
        },
    )
    assert t.tool_calls == ["reorder", "preview_order"]
    (preview,) = t.of("preview")
    shown = preview["preview"]["order_preview"]
    assert shown["restaurant"]["id"] == "R001"
    assert [(line["dish_id"], line["quantity"]) for line in shown["lines"]] == [("D0001", 1)]
    cart = (await rest(token, "GET", "/api/v1/cart")).json()["cart"]
    assert [line["dish_id"] for line in cart["lines"]] == ["D0001"]  # the old line is gone

    placed = await chat(token, "yes")
    (order,) = placed.of("order")
    assert order["order"]["restaurant"]["id"] == "R001" and len(await orders(token)) == 3


# --- voice ------------------------------------------------------------------------------------


def speech(t: Turn) -> str:
    (event,) = t.of("speech")
    return event["text"]


async def test_a_voice_preview_is_read_back_from_server_data(chat: Chat, token: str, rest: Any):
    mock = {"intent": ORDER, "steps": preview_steps(2)}
    t = await chat(token, "two mysore masala dosa", mock, voice=True)
    (card,) = t.of("preview")
    data = card["preview"]["order_preview"]
    assert speech(t) == (
        f"2 × Mysore Masala Dosa from {data['restaurant']['name']}. "
        f"Total {data['bill']['total']:,} rupees, arriving in about {data['eta_minutes']} "
        "minutes. Say yes to place the order."
    )
    assert t.events[-3:-1] == [t.usage, t.of("speech")[0]]
    # Speech is derived, never stored: the stored turn has no speech part.
    turns = (await rest(token, "GET", "/api/chat")).json()["turns"]
    assert all(p["type"] != "speech" for turn in turns for p in turn["parts"])


async def test_a_spoken_yes_places_the_order(chat: Chat, token: str, orders: Orders):
    mock = {"intent": ORDER, "steps": preview_steps()}
    first = await chat(token, "one mysore masala dosa", mock, voice=True)
    assert speech(first).endswith("Say yes to place the order.") and await orders(token) == []
    placed = await chat(token, "yes", voice=True)
    assert len(placed.of("order")) == 1 and len(await orders(token)) == 1
    assert placed.tool_calls == ["place_order"] and placed.model_calls == 0
    name = placed.of("order")[0]["order"]["restaurant"]["name"]
    assert speech(placed).startswith("Order placed with")
    assert speech(placed) == f"Order placed with {name}. I'll tell you when it's on the way."


async def test_a_voice_confirm_again_asks_for_a_second_yes(chat: Chat, token: str, orders: Orders):
    mock = {"intent": ORDER, "steps": preview_steps(6)}  # above ₹2,000
    await chat(token, "six mysore masala dosa", mock, voice=True)
    first = await chat(token, "yes", voice=True)
    (again,) = first.of("preview")
    total = again["preview"]["order_preview"]["bill"]["total"]
    assert speech(first) == (
        f"The total is {total:,} rupees, which is above 2,000 rupees. Say yes again to place it."
    )
    assert await orders(token) == []
    second = await chat(token, "yes", voice=True)
    assert speech(second).startswith("Order placed with") and len(await orders(token)) == 1


async def test_a_voice_clarify_speaks_the_question(chat: Chat, token: str):
    t = await chat(token, "something nice", {"intent": {**ORDER, "has_target": False}}, voice=True)
    (clarify,) = t.of("clarify")
    assert speech(t) == clarify["question"]


async def test_a_voice_error_speaks_a_generic_sentence(chat: Chat, token: str):
    t = await chat(
        token, "dosa please", {"intent": ORDER, "steps": []}, expect_error=True, voice=True
    )
    assert t.of("error") and speech(t) == "Sorry, something went wrong. Please try again."
    assert [e["type"] for e in t.events[-4:]] == ["error", "usage", "speech", "done"]


async def test_voice_model_text_is_spoken_when_there_is_no_card(chat: Chat, token: str):
    mock = {"intent": SMALLTALK, "steps": [{"text": "**Hello!** I can help you order food."}]}
    t = await chat(token, "thanks", mock, voice=True)
    assert speech(t) == "Hello! I can help you order food."


@pytest.mark.parametrize("voice", ["true", 1, 0, None, [], {}])
async def test_voice_must_be_a_boolean(base_url: str, token: str, voice: Any):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        r = await http.post(
            "/api/chat",
            json={"message": "thanks", "voice": voice},
            headers={"authorization": f"Bearer {token}"},
        )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["details"] == {"field": "voice"}


async def test_voice_false_is_the_plain_stream(chat: Chat, base_url: str, token: str):
    mock = {"intent": SMALLTALK, "steps": [{"text": "Hello."}]}
    async with httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http:
        r = await http.post(
            "/api/chat",
            json={"message": "thanks", "voice": False},
            headers={"authorization": f"Bearer {token}", "x-genie-mock": mock_header(mock)},
        )
    assert r.status_code == 200
    events = parse_sse(r.text)
    assert [e["type"] for e in events] == ["text", "usage", "done"]


async def test_a_503_on_the_primary_model_still_completes_the_turn(
    chat: Chat, token: str, orders: Orders
):
    """The primary model is unavailable for one of the calls; the fallback serves it and the
    turn ends as if nothing happened."""
    steps = preview_steps()
    steps[1] = {**steps[1], "primary_fails_with": 503}
    t = await chat(token, "one mysore masala dosa", {"intent": ORDER, "steps": steps})
    assert t.of("error") == [] and t.of("notice") == []
    assert t.tool_calls == ["add_to_cart", "preview_order"]
    assert [e["ok"] for e in t.of("tool_end")] == [True, True]
    assert [p["stage"] for p in t.of("preview")] == ["confirm"]
    assert t.text == "That comes to ₹343. Shall I place the order?"
    assert t.usage["model"] == "mock-fallback"  # the model that served the last call
    assert await orders(token) == []


async def test_a_guests_allergy_is_for_this_order_only(chat: Chat, token: str, rest: Any):
    """Seen in a real chat: a guest's dairy and nut allergies ended up in the user's profile."""
    t = await chat(
        token,
        "a dessert for my guest who has a severe dairy and tree nut allergy",
        {
            "intent": {**ORDER, "declared_allergens": ["dairy", "tree nut"]},
            "steps": [{"text": "Which one?"}],
        },
    )
    (notice,) = t.of("notice")
    assert notice["code"] == "kept_for_this_order"
    assert notice["content"] == (
        "I'll keep dairy and tree nut out of this order. Your own allergies stay as they are."
    )
    profile = (await rest(token, "GET", "/api/v1/profile")).json()["profile"]
    assert profile["allergens"] == ["peanut"]
    # It holds in the turns that do not mention it.
    found = await rest(token, "GET", "/api/v1/restaurants?query=gulab%20jamun")
    dishes = [d for r in found.json()["restaurants"] for d in r["matching_dishes"]]
    milky = next(d for d in dishes if "dairy" in d["allergens"])
    drafted = {"dishes": [{"dish_id": milky["id"]}]}
    later = await chat(
        token,
        f"add the {milky['name']}",
        {
            "intent": {**ORDER, "dish": milky["name"]},
            "steps": [
                {"tool_calls": [{"name": "draft_order", "args": drafted}]},
                {"text": "It has dairy."},
            ],
        },
    )
    assert "allergens_added" not in [n["code"] for n in later.of("notice")]
    assert (await rest(token, "GET", "/api/v1/cart")).json()["cart"]["lines"] == []


async def test_an_allergy_nobody_is_named_for_is_not_saved(chat: Chat, token: str, rest: Any):
    t = await chat(
        token,
        "one dosa please. soy allergy",
        {"intent": {**ORDER, "declared_allergens": ["soy"]}, "steps": [{"text": "Ok."}]},
    )
    (notice,) = t.of("notice")
    assert notice["code"] == "kept_for_this_order"
    assert "I'm allergic to soy" in notice["content"]
    profile = (await rest(token, "GET", "/api/v1/profile")).json()["profile"]
    assert profile["allergens"] == ["peanut"]


async def test_a_guests_allergy_the_menus_do_not_track_is_said(chat: Chat, token: str, rest: Any):
    t = await chat(
        token,
        "dinner for a friend who is allergic to mustard",
        {"intent": {**ORDER, "declared_allergens": ["mustard"]}, "steps": [{"text": "Ok."}]},
    )
    (notice,) = t.of("notice")
    assert "mustard" in notice["content"] and "check with the restaurant" in notice["content"]
    profile = (await rest(token, "GET", "/api/v1/profile")).json()["profile"]
    assert profile["allergens_untracked"] == []
