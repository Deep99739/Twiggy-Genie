"""/api/chat in-process: what the route checks before a turn starts, with the turn faked.

The turn itself (models, MCP loopback, ordering) is covered end to end in
tests/e2e/test_chat.py; here `run_turn` is replaced so each check is isolated and quick.
"""

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from twiggy.api import chat as chat_routes
from twiggy.config import get_settings
from twiggy.core.constants import CHAT_TURNS_PER_MINUTE, MAX_CHAT_MESSAGE_CHARS
from twiggy.db.models import ChatTurn
from twiggy.genie.turns import finish

URL = "/api/chat"


async def _end(turn: dict[str, Any]) -> None:
    """What the real turn does before `done`: store the reply."""
    async with turn["sessionmaker"]() as session:
        await finish(
            session,
            turn["turn_id"],
            status="done",
            parts=[{"type": "text", "text": "Hello"}],
            model_messages=[],
            trace={},
        )


class FakeTurns:
    """Stands in for `run_turn`: records its arguments, streams a fixed reply. With `ends`
    off, the turn is left running, as while a real one works."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.ends = True

    def __call__(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(kwargs)

        async def events() -> AsyncIterator[dict[str, Any]]:
            yield {"type": "text", "delta": "Hello"}
            if self.ends:
                await _end(kwargs)
            yield {"type": "done"}

        return events()


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch) -> FakeTurns:
    fake = FakeTurns()
    monkeypatch.setattr(chat_routes, "run_turn", fake)
    return fake


@pytest.fixture
def mocks_allowed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ALLOW_MOCK_MODELS", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _user(client: AsyncClient) -> tuple[dict[str, str], str]:
    """A fresh eval user: (auth headers, user id)."""
    r = await client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"]})
    assert r.status_code == 200, r.text
    return {"authorization": f"Bearer {r.json()['token']}"}, r.json()["user_id"]


async def _token(client: AsyncClient) -> dict[str, str]:
    return (await _user(client))[0]


def _events(body: str) -> list[dict[str, Any]]:
    chunks = [c for c in body.split("\n\n") if c and not c.startswith(":")]  # ":" is a ping
    return [json.loads(chunk.removeprefix("data: ")) for chunk in chunks]


async def test_requires_auth(client: AsyncClient, turns: FakeTurns):
    assert (await client.post(URL, json={"message": "hi"})).status_code == 401
    assert (await client.get(URL)).status_code == 401
    assert (await client.delete(URL)).status_code == 401
    assert turns.calls == []


async def test_streams_events_with_the_headers(client: AsyncClient, turns: FakeTurns):
    r = await client.post(URL, json={"message": "hi"}, headers=await _token(client))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["x-accel-buffering"] == "no"
    assert _events(r.text) == [{"type": "text", "delta": "Hello"}, {"type": "done"}]
    assert turns.calls[0]["message"] == "hi"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"message": ""},
        {"message": "   \n "},
        {"message": 42},
        {"message": None},
        {"message": "x" * (MAX_CHAT_MESSAGE_CHARS + 1)},
        {"message": "yes" + " " * MAX_CHAT_MESSAGE_CHARS},  # length is checked before yes/no
        ["hi"],
    ],
)
async def test_bad_messages_are_422_and_start_nothing(
    client: AsyncClient, turns: FakeTurns, body: Any
):
    r = await client.post(URL, json=body, headers=await _token(client))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_input"
    assert turns.calls == []


async def test_the_longest_message_is_accepted(client: AsyncClient, turns: FakeTurns):
    message = "a" * MAX_CHAT_MESSAGE_CHARS
    r = await client.post(URL, json={"message": message}, headers=await _token(client))
    assert r.status_code == 200 and turns.calls[0]["message"] == message


async def test_a_body_that_is_not_json_is_400(client: AsyncClient, turns: FakeTurns):
    r = await client.post(URL, content=b"hello", headers=await _token(client))
    assert r.status_code == 400 and turns.calls == []


async def test_cookie_requests_must_be_json(client: AsyncClient, turns: FakeTurns):
    r = await client.post(
        "/api/auth/signup",
        json={"email": "meera@example.in", "password": "longenough", "name": "Meera"},
    )
    assert r.status_code == 200  # the client now holds the session cookie
    form = await client.post(
        URL, content=b"message=hi", headers={"content-type": "application/x-www-form-urlencoded"}
    )
    assert form.status_code == 415 and turns.calls == []
    assert (await client.post(URL, json={"message": "hi"})).status_code == 200
    assert (await client.delete(URL)).status_code == 415  # DELETE needs X-Requested-With
    assert (await client.delete(URL, headers={"x-requested-with": "fetch"})).status_code == 200


async def test_turns_are_rate_limited_per_user(client: AsyncClient, turns: FakeTurns):
    auth = await _token(client)
    statuses = [
        (await client.post(URL, json={"message": "hi"}, headers=auth)).status_code
        for _ in range(CHAT_TURNS_PER_MINUTE)
    ]
    assert statuses == [200] * CHAT_TURNS_PER_MINUTE
    refused = await client.post(URL, json={"message": "hi"}, headers=auth)
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert refused.json()["error"]["code"] == "rate_limited"
    assert len(turns.calls) == CHAT_TURNS_PER_MINUTE
    # Another user is unaffected.
    other = await client.post(URL, json={"message": "hi"}, headers=await _token(client))
    assert other.status_code == 200


async def test_a_running_chat_refuses_another_message(client: AsyncClient, turns: FakeTurns):
    turns.ends = False
    auth = await _token(client)
    message_id = "0b0f6a86-5c0e-4a7e-9d0c-1f2e3d4c5b6a"
    sent = await client.post(URL, json={"message": "hi", "message_id": message_id}, headers=auth)
    chat_id = sent.headers["x-chat-id"]
    for body in ({"message": "hi", "message_id": message_id}, {"message": "and a coffee"}):
        refused = await client.post(URL, json=body, headers=auth)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "chat_busy"
        assert refused.json()["error"]["details"] == {"chat_id": chat_id, "message_id": message_id}
    assert len(turns.calls) == 1
    (turn,) = (await client.get(URL, headers=auth)).json()["turns"]
    assert (turn["user_text"], turn["status"]) == ("hi", "running")


async def test_somebody_elses_message_id_is_not_a_repeat(client: AsyncClient, turns: FakeTurns):
    body = {"message": "hi", "message_id": "0b0f6a86-5c0e-4a7e-9d0c-1f2e3d4c5b6a"}
    for _ in range(2):
        r = await client.post(URL, json=body, headers=await _token(client))
        assert r.status_code == 200
    assert len(turns.calls) == 2


async def test_mock_header_has_no_effect_without_the_flag(client: AsyncClient, turns: FakeTurns):
    assert not get_settings().ALLOW_MOCK_MODELS
    auth = await _token(client)
    for value in ("%%% garbage %%%", base64.b64encode(b'{"steps": [{"text": "hi"}]}').decode()):
        r = await client.post(URL, json={"message": "hi"}, headers={**auth, "x-genie-mock": value})
        assert r.status_code == 200
    assert [(c["model"], c["intent_model"]) for c in turns.calls] == [(None, None)] * 2


async def test_a_malformed_mock_header_is_400_with_the_flag(
    client: AsyncClient, turns: FakeTurns, mocks_allowed: None
):
    auth = await _token(client)
    r = await client.post(URL, json={"message": "hi"}, headers={**auth, "x-genie-mock": "%%%"})
    assert r.status_code == 400 and turns.calls == []
    good = base64.b64encode(json.dumps({"steps": [{"text": "hi"}]}).encode()).decode()
    r = await client.post(URL, json={"message": "hi"}, headers={**auth, "x-genie-mock": good})
    assert r.status_code == 200
    assert turns.calls[0]["model"] is not None and turns.calls[0]["intent_model"] is not None


async def test_history_lists_and_clears_only_the_callers_turns(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
):
    (mine, my_id), (theirs, their_id) = await _user(client), await _user(client)
    async with sessionmaker() as s:
        for i, user_id in enumerate((my_id, my_id, their_id)):
            s.add(
                ChatTurn(
                    id=f"turn_{i}",
                    user_id=user_id,
                    chat_id=f"chat_{user_id}",
                    user_text=f"message {i}",
                    parts=[{"type": "text", "text": f"reply {i}"}],
                    model_messages=[],
                )
            )
            await s.flush()  # created_at is the insert time, so the order is the insert order
        await s.commit()

    listed = (await client.get(URL, headers=mine)).json()["turns"]
    assert [t["user_text"] for t in listed] == ["message 0", "message 1"]
    assert listed[0]["parts"] == [{"type": "text", "text": "reply 0"}]
    assert set(listed[0]) == {"user_text", "parts", "created_at", "status"}
    assert listed[0]["status"] == "done"

    assert (await client.delete(URL, headers=mine)).status_code == 200
    assert (await client.get(URL, headers=mine)).json() == {"chat_id": None, "turns": []}
    theirs_listed = (await client.get(URL, headers=theirs)).json()["turns"]
    assert [t["user_text"] for t in theirs_listed] == ["message 2"]
    async with sessionmaker() as s:
        left = (await s.scalars(select(ChatTurn.user_id))).all()
    assert left == [their_id]


async def test_a_quiet_turn_gets_keep_alive_comments(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    async def slow(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        await asyncio.sleep(0.3)
        yield {"type": "text", "delta": "Hello"}
        yield {"type": "done"}

    monkeypatch.setattr(chat_routes, "run_turn", slow)
    monkeypatch.setattr(chat_routes, "PING_SECONDS", 0.05)
    r = await client.post(URL, json={"message": "hi"}, headers=await _token(client))
    assert r.status_code == 200
    assert ": ping" in r.text  # comments that every SSE client ignores
    assert _events(r.text) == [{"type": "text", "delta": "Hello"}, {"type": "done"}]


def _full_turn(i: int) -> list[dict[str, Any]]:
    menu = {"ok": True, "dishes": [{"id": "D0001", "name": "Dosa"}] * 20, "messages": []}
    refused = {
        "ok": False,
        "error": {"code": "allergen_conflict", "message": "contains peanut", "details": {}},
        "messages": [],
    }
    return [
        {"type": "tool_start", "id": f"c{i}", "name": "get_menu", "input": {}},
        {
            "type": "tool_end",
            "id": f"c{i}",
            "name": "get_menu",
            "ok": True,
            "result": menu,
            "ms": 3,
        },
        {
            "type": "tool_end",
            "id": f"d{i}",
            "name": "add_to_cart",
            "ok": False,
            "result": refused,
            "ms": 2,
        },
        {"type": "clarify", "question": "Which one?", "chips": ["A", "B"]},
        {"type": "preview", "stage": "confirm", "preview": {"confirmation_id": f"cnf_{i}"}},
        {"type": "order", "order": {"order_id": f"ord_{i}", "status": "PLACED"}},
        {"type": "text", "text": f"reply {i}"},
    ]


async def test_history_returns_the_last_50_turns_with_older_tool_results_trimmed(
    client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
):
    headers, user_id = await _user(client)
    async with sessionmaker() as s:
        for i in range(60):
            s.add(
                ChatTurn(
                    id=f"turn_{i:02d}",
                    user_id=user_id,
                    chat_id=f"chat_{user_id}",
                    user_text=f"message {i}",
                    parts=_full_turn(i),
                    model_messages=[],
                )
            )
            await s.flush()
        await s.commit()

    listed = (await client.get(URL, headers=headers)).json()["turns"]
    assert chat_routes.HISTORY_LIMIT == 50 and chat_routes.FULL_RESULT_TURNS == 5
    assert [t["user_text"] for t in listed] == [f"message {i}" for i in range(10, 60)]
    for turn, i in zip(listed, range(10, 60), strict=True):
        parts = turn["parts"]
        if i >= 55:  # the last five: exactly as stored
            assert parts == _full_turn(i)
            continue
        ends = [p for p in parts if p["type"] == "tool_end"]
        assert [e["result"] for e in ends] == [
            {"ok": True, "code": None},
            {"ok": False, "code": "allergen_conflict"},
        ]
        # Everything but tool_end results is untouched: previews, orders, questions, text.
        others = [p for p in parts if p["type"] != "tool_end"]
        assert others == [p for p in _full_turn(i) if p["type"] != "tool_end"]
        assert [{k: v for k, v in e.items() if k != "result"} for e in ends] == [
            {k: v for k, v in p.items() if k != "result"}
            for p in _full_turn(i)
            if p["type"] == "tool_end"
        ]
