"""A chat turn that overlaps another, is sent twice, loses its reader or loses its server.

Real server processes on the real test database, with scripted models (see test_chat.py). A
model step with `pause_seconds` is a slow provider. To hold an order up partway, a test
locks the user's cart row, which placing an order needs.
"""

import asyncio
import signal
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.e2e.conftest import (
    EvalUser,
    Server,
    local_only,
    post_token,
    run_server_process,
    wait_until,
)
from tests.e2e.test_chat import ORDER, SMALLTALK, TURN_SECONDS, mock_header, parse_sse
from twiggy.db.models import Cart, ChatTurn
from twiggy.genie import turns

pytestmark = [local_only, pytest.mark.usefixtures("live_server")]

Maker = async_sessionmaker[AsyncSession]

ADD = {"tool_calls": [{"name": "add_to_cart", "args": {"dish_id": "D0001"}}]}
PREVIEW = {"tool_calls": [{"name": "preview_order", "args": {}}]}
ADDS_ONE = {"intent": ORDER, "steps": [ADD, {"text": "Added one."}]}
ADDS_ONE_SLOWLY = {"intent": ORDER, "steps": [ADD, {"text": "Added one.", "pause_seconds": 3}]}
STALLS = {"intent": ORDER, "steps": [ADD, {"text": "Added", "pause_seconds": 300}]}
PREVIEWS = {"intent": ORDER, "steps": [ADD, PREVIEW, {"text": "Here is your order."}]}
CHATS = {"intent": SMALLTALK, "steps": [{"text": "Hello."}]}


def new_message_id() -> str:
    return str(uuid.uuid4())


class Api:
    """One user of one server."""

    def __init__(self, base_url: str, token: str) -> None:
        self.http = httpx.AsyncClient(
            base_url=base_url, timeout=TURN_SECONDS, headers={"authorization": f"Bearer {token}"}
        )

    async def send(
        self, text: str, mock: dict[str, Any] | None = None, **fields: Any
    ) -> httpx.Response:
        headers = {"x-genie-mock": mock_header(mock)} if mock is not None else {}
        return await self.http.post("/api/chat", json={"message": text, **fields}, headers=headers)

    async def say(
        self, text: str, mock: dict[str, Any] | None = None, **fields: Any
    ) -> list[dict[str, Any]]:
        r = await self.send(text, mock, **fields)
        assert r.status_code == 200, r.text
        return parse_sse(r.text)

    async def turns(self) -> list[dict[str, Any]]:
        r = await self.http.get("/api/chat")
        assert r.status_code == 200, r.text
        return r.json()["turns"]

    async def ended(self) -> bool:
        return (await self.turns())[-1]["status"] != "running"

    async def orders(self) -> list[dict[str, Any]]:
        return (await self.http.get("/api/v1/orders")).json()["orders"]

    async def cart_quantities(self) -> list[int]:
        cart = (await self.http.get("/api/v1/cart")).json()["cart"]
        return [item["quantity"] for item in cart["lines"]]


@pytest.fixture
async def api(base_url: str, eval_user: EvalUser) -> AsyncIterator[Api]:
    api = Api(base_url, eval_user.token)
    yield api
    await api.http.aclose()


async def last_row(sessionmaker: Maker, user_id: str) -> ChatTurn | None:
    async with sessionmaker() as s:
        return await s.scalar(
            select(ChatTurn).where(ChatTurn.user_id == user_id).order_by(desc(ChatTurn.created_at))
        )


async def is_running(sessionmaker: Maker, user_id: str, text: str) -> None:
    """Wait until the user's message `text` is stored and being answered."""

    async def stored() -> bool:
        row = await last_row(sessionmaker, user_id)
        return row is not None and row.user_text == text and row.status == "running"

    assert await wait_until(stored, within=10, interval=0.05)


async def placement_started(sessionmaker: Maker, user_id: str) -> None:
    async def noted() -> bool:
        row = await last_row(sessionmaker, user_id)
        return row is not None and turns.unanswered_placement(row.parts) is not None

    assert await wait_until(noted, within=10, interval=0.05)
    await asyncio.sleep(0.5)  # the call itself follows at once


async def end_leases(sessionmaker: Maker, user_id: str) -> None:
    """As if LEASE_SECONDS had gone by since the server died."""
    async with sessionmaker() as s:
        await s.execute(
            update(ChatTurn)
            .where(ChatTurn.user_id == user_id, ChatTurn.status == "running")
            .values(lease_until=func.clock_timestamp() - timedelta(seconds=1))
        )
        await s.commit()


@asynccontextmanager
async def cart_held(sessionmaker: Maker, user_id: str) -> AsyncIterator[None]:
    """While open, an order for this user's cart waits."""
    async with sessionmaker() as s:
        held = await s.scalars(select(Cart).where(Cart.user_id == user_id).with_for_update())
        assert held.all()
        yield


def of(events: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [e for e in events if e["type"] == kind]


def told(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a reply says, without the usage numbers and the end mark."""
    return [e for e in events if e["type"] not in {"usage", "done"}]


# --- the same message twice, and two messages at once ----------------------------------------


async def test_the_same_message_sent_twice_at_once_runs_once(api: Api):
    message_id = new_message_id()
    first, second = await asyncio.gather(
        *(api.send("one masala dosa", ADDS_ONE_SLOWLY, message_id=message_id) for _ in range(2))
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert await api.cart_quantities() == [1]
    assert len(await api.turns()) == 1


async def test_a_message_sent_again_gets_its_stored_reply(api: Api):
    message_id = new_message_id()
    first = await api.send("one masala dosa", ADDS_ONE, message_id=message_id)
    # Whatever the retry's script says does not matter: nothing runs.
    again = await api.send("one masala dosa", ADDS_ONE, message_id=message_id.upper())
    assert first.status_code == again.status_code == 200
    assert parse_sse(again.text)[-1] == {"type": "done"}
    assert of(parse_sse(again.text), "tool_end") == of(parse_sse(first.text), "tool_end")
    said = ["".join(e["delta"] for e in of(parse_sse(r.text), "text")) for r in (first, again)]
    assert said == ["Added one.", "Added one."]
    assert again.headers["x-chat-id"] == first.headers["x-chat-id"]
    assert await api.cart_quantities() == [1]
    assert len(await api.turns()) == 1


async def test_a_reply_told_again_is_spoken_again(api: Api):
    message_id = new_message_id()
    first = await api.say("thanks a lot", CHATS, message_id=message_id, voice=True)
    again = await api.say("thanks a lot", CHATS, message_id=message_id, voice=True)
    assert of(again, "speech") == of(first, "speech") != []
    assert of(await api.say("thanks a lot", CHATS, message_id=message_id), "speech") == []


async def test_a_yes_sent_again_shows_the_same_order(api: Api):
    await api.say("one masala dosa", PREVIEWS)
    message_id = new_message_id()
    first = await api.say("yes", message_id=message_id)
    again = await api.say("yes", message_id=message_id)
    assert told(again) == told(first)
    (order,) = await api.orders()
    assert of(again, "order")[0]["order"]["order_id"] == order["order_id"]


async def test_another_message_waits_for_the_reply(
    api: Api, eval_user: EvalUser, sessionmaker: Maker
):
    slow = asyncio.create_task(api.send("one masala dosa", ADDS_ONE_SLOWLY))
    await is_running(sessionmaker, eval_user.user_id, "one masala dosa")
    refused = await api.send("and a coffee", ADDS_ONE, message_id=(message_id := new_message_id()))
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["code"] == "chat_busy" and "still answering" in error["message"]
    first = await slow
    assert first.status_code == 200
    assert error["details"] == {"chat_id": first.headers["x-chat-id"], "message_id": None}
    # A refused message was never taken, so it can be sent again under the same id.
    assert [t["user_text"] for t in await api.turns()] == ["one masala dosa"]
    assert (await api.send("and a coffee", CHATS, message_id=message_id)).status_code == 200
    assert [t["user_text"] for t in await api.turns()] == ["one masala dosa", "and a coffee"]


async def test_two_first_messages_at_once_are_one_chat(api: Api):
    """With no chat yet and no chat named, both mean the same new chat."""
    answers = await asyncio.gather(
        api.send("one masala dosa", ADDS_ONE_SLOWLY), api.send("a medu vada", ADDS_ONE_SLOWLY)
    )
    assert sorted(r.status_code for r in answers) == [200, 409]
    assert await api.cart_quantities() == [1]


async def test_another_chat_is_not_held_up(api: Api, eval_user: EvalUser, sessionmaker: Maker):
    slow = asyncio.create_task(api.send("one masala dosa", ADDS_ONE_SLOWLY))
    await is_running(sessionmaker, eval_user.user_id, "one masala dosa")
    assert (await api.send("thanks a lot", CHATS, chat_id=None)).status_code == 200
    assert (await slow).status_code == 200


@pytest.mark.parametrize("message_id", ["", "abc", 7, None, ["x"]])
async def test_a_message_id_is_a_uuid(api: Api, message_id: Any):
    r = await api.send("thanks a lot", CHATS, message_id=message_id)
    assert r.status_code == 422
    assert r.json()["error"]["details"] == {"field": "message_id"}


# --- the reader goes away --------------------------------------------------------------------


async def test_a_reply_nobody_reads_is_finished_and_kept(
    api: Api, base_url: str, eval_user: EvalUser
):
    headers = {
        "authorization": f"Bearer {eval_user.token}",
        "x-genie-mock": mock_header(ADDS_ONE_SLOWLY),
    }
    async with (
        httpx.AsyncClient(base_url=base_url, timeout=TURN_SECONDS) as http,
        http.stream("POST", "/api/chat", json={"message": "one dosa"}, headers=headers) as r,
    ):
        assert r.status_code == 200
    # Reopened at once: the message is there, and its reply is on the way.
    (turn,) = await api.turns()
    assert (turn["user_text"], turn["status"], turn["parts"]) == ("one dosa", "running", [])
    assert await wait_until(api.ended, within=15, interval=0.2)
    (turn,) = await api.turns()
    assert turn["status"] == "done"
    assert {"type": "text", "text": "Added one."} in turn["parts"]
    assert await api.cart_quantities() == [1]


# --- the server goes away --------------------------------------------------------------------

StartServer = Callable[..., Awaitable[Server]]


@pytest.fixture
async def start_server(
    sessionmaker: Maker, tmp_path_factory: pytest.TempPathFactory
) -> AsyncIterator[StartServer]:
    """`await start_server(**env)`: a server of this test's own, to kill or stop."""
    running: list[Any] = []

    async def _start(**env: str) -> Server:
        manager = run_server_process(tmp_path_factory, **env)
        running.append(manager)
        return await asyncio.to_thread(manager.__enter__)

    yield _start
    for manager in reversed(running):
        await asyncio.to_thread(manager.__exit__, None, None, None)


async def own_user(server: Server) -> tuple[Api, str]:
    r = await post_token(server.url, {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"})
    return Api(server.url, r.json()["token"]), r.json()["user_id"]


async def cut_off(request: Awaitable[httpx.Response]) -> None:
    with pytest.raises(httpx.TransportError):
        await request


async def test_a_server_killed_mid_reply_does_not_lock_the_chat(
    api: Api, eval_user: EvalUser, sessionmaker: Maker, start_server: StartServer
):
    dying = await start_server()
    on_dying = Api(dying.url, eval_user.token)
    message_id = new_message_id()
    request = asyncio.create_task(on_dying.send("one dosa", STALLS, message_id=message_id))
    await is_running(sessionmaker, eval_user.user_id, "one dosa")
    await asyncio.sleep(1)
    dying.proc.kill()
    await cut_off(request)

    # Another server (here, the one already up): the message is kept, and for a while the
    # reply may still be coming.
    (turn,) = await api.turns()
    assert (turn["user_text"], turn["status"]) == ("one dosa", "running")
    assert (await api.send("hello?", CHATS)).status_code == 409
    # The real wait, not a shortened one: within the lease it is seen to be gone.
    assert await wait_until(api.ended, within=turns.LEASE_SECONDS + 5)
    (turn,) = await api.turns()
    assert turn["status"] == "interrupted"
    (notice,) = of(turn["parts"], "notice")
    row = await last_row(sessionmaker, eval_user.user_id)
    assert row is not None and row.trace is not None and row.trace_id is not None
    assert notice["code"] == "interrupted" and row.trace_id in notice["content"]
    assert "cart and orders" in notice["content"]
    assert row.trace["failure"] == "server_stopped"
    # Sent again under its id, it does not run again; a new message is answered.
    again = await api.say("one dosa", ADDS_ONE, message_id=message_id)
    assert told(again) == turn["parts"]
    assert "Hello." in str(await api.say("thanks", CHATS))


async def test_an_order_placed_as_the_server_died_is_shown(
    api: Api, base_url: str, eval_user: EvalUser, sessionmaker: Maker, start_server: StartServer
):
    """Genie's server dies while the order is being placed, by a server that lives."""
    dying = await start_server(INTERNAL_MCP_URL=base_url)
    on_dying = Api(dying.url, eval_user.token)
    await on_dying.say("one masala dosa", PREVIEWS)
    message_id = new_message_id()
    async with cart_held(sessionmaker, eval_user.user_id):
        request = asyncio.create_task(on_dying.send("yes", message_id=message_id))
        await placement_started(sessionmaker, eval_user.user_id)
        dying.proc.kill()
        await cut_off(request)
    await end_leases(sessionmaker, eval_user.user_id)

    async def placed() -> bool:
        return len(await api.orders()) == 1

    was_placed = await wait_until(placed, within=5, interval=0.2)
    turn = (await api.turns())[-1]
    assert turn["status"] == "interrupted" and of(turn["parts"], "notice")
    shown = [p["order"]["order_id"] for p in of(turn["parts"], "order")]
    assert shown == [o["order_id"] for o in await api.orders()]
    assert was_placed, "the order was rolled back when its caller died; nothing to show"
    # Read again, or sent again, it is still shown once and nothing more is placed.
    assert of(await api.say("yes", message_id=message_id), "order") == of(turn["parts"], "order")
    assert len(of((await api.turns())[-1]["parts"], "order")) == 1
    assert len(await api.orders()) == 1


async def test_an_order_not_placed_when_the_server_died_is_not_claimed(
    api: Api, eval_user: EvalUser, sessionmaker: Maker, start_server: StartServer
):
    dying = await start_server()
    on_dying = Api(dying.url, eval_user.token)
    await on_dying.say("one masala dosa", PREVIEWS)
    async with cart_held(sessionmaker, eval_user.user_id):
        request = asyncio.create_task(on_dying.send("yes"))
        await placement_started(sessionmaker, eval_user.user_id)
        dying.proc.kill()  # Genie, and the placement with it
        await cut_off(request)
    await end_leases(sessionmaker, eval_user.user_id)
    turn = (await api.turns())[-1]
    assert turn["status"] == "interrupted"
    assert of(turn["parts"], "order") == [] == await api.orders()
    assert "Check your cart and orders" in of(turn["parts"], "notice")[0]["content"]


async def test_a_yes_after_a_cut_off_reply_places_nothing(
    api: Api, eval_user: EvalUser, sessionmaker: Maker
):
    """The preview before it is no longer the last thing the user was shown."""
    await api.say("one masala dosa", PREVIEWS)
    row = await last_row(sessionmaker, eval_user.user_id)
    assert row is not None
    async with sessionmaker() as s:
        await turns.begin(
            s, user_id=row.user_id, chat_id=row.chat_id, message="make it two", message_id=None
        )
    await end_leases(sessionmaker, eval_user.user_id)
    events = await api.say("yes", CHATS)
    assert of(events, "tool_start") == [] and of(events, "order") == []
    assert await api.orders() == []
    assert [t["status"] for t in await api.turns()] == ["done", "interrupted", "done"]


async def test_a_deploy_lets_a_reply_finish(sessionmaker: Maker, start_server: StartServer):
    server = await start_server()
    api, user_id = await own_user(server)
    request = asyncio.create_task(api.send("one masala dosa", ADDS_ONE_SLOWLY))
    await is_running(sessionmaker, user_id, "one masala dosa")
    server.proc.send_signal(signal.SIGTERM)
    await asyncio.sleep(0.5)
    # Nothing new starts, and the refusal says when to try again.
    refused = await api.send("thanks a lot", CHATS)
    assert refused.status_code == 503 and refused.headers["retry-after"]
    assert refused.json()["error"]["code"] == "restarting"
    reply = await request
    assert "Added one." in reply.text and of(parse_sse(reply.text), "error") == []
    assert await asyncio.to_thread(server.proc.wait, 15) is not None
    row = await last_row(sessionmaker, user_id)
    assert row is not None and row.status == "done"


async def test_a_second_sigterm_does_not_wait(sessionmaker: Maker, start_server: StartServer):
    server = await start_server()
    api, user_id = await own_user(server)
    request = asyncio.create_task(api.send("one masala dosa", STALLS))
    await is_running(sessionmaker, user_id, "one masala dosa")
    await asyncio.sleep(1)
    server.proc.send_signal(signal.SIGTERM)
    await asyncio.sleep(0.5)
    assert server.proc.poll() is None
    server.proc.send_signal(signal.SIGTERM)
    assert await asyncio.to_thread(server.proc.wait, 15) is not None
    await asyncio.gather(request, return_exceptions=True)
    row = await last_row(sessionmaker, user_id)
    assert row is not None and row.status == "interrupted"
    assert of(row.parts, "text") == [] and of(row.parts, "notice")


async def test_an_idle_server_stops_at_once(start_server: StartServer):
    server = await start_server()
    server.proc.send_signal(signal.SIGTERM)
    assert await asyncio.to_thread(server.proc.wait, 5) is not None


# --- the reference ---------------------------------------------------------------------------


async def test_a_failed_reply_can_be_traced(sessionmaker: Maker, start_server: StartServer):
    server = await start_server(LOG_LEVEL="INFO")
    api, user_id = await own_user(server)
    failing = {
        "intent": ORDER,
        "steps": [
            ADD,
            {"tool_calls": [{"name": "no_such_tool", "args": {"note": "secret words"}}]},
        ],
    }
    events = await api.say("a dosa, my secret words", failing)
    row = await last_row(sessionmaker, user_id)
    assert row is not None and row.trace is not None and row.trace_id is not None
    assert of(events, "error")[0]["message"].endswith(f"Reference: {row.trace_id}")
    trace = row.trace
    assert trace["failure"] and trace["ms"] > 0
    assert [m["failure"] for m in trace["model_calls"]][:3] == [None, None, None]
    assert trace["model_calls"][-1]["failure"]
    codes = {(t["name"], t["code"]) for t in trace["tool_calls"]}
    assert {("add_to_cart", "ok"), ("unknown_tool", "invalid_call")} <= codes
    assert "secret words" not in str(trace) and "D0001" not in str(trace)
    assert "no_such_tool" not in str(trace)
    log = server.log.read_text()
    assert f"[{row.trace_id}]" in log and "secret words" not in log


async def test_a_normal_reply_shows_no_reference(
    api: Api, eval_user: EvalUser, sessionmaker: Maker
):
    r = await api.send("one masala dosa", ADDS_ONE)
    assert "Reference" not in r.text and "tw_" not in r.text
    row = await last_row(sessionmaker, eval_user.user_id)
    assert row is not None and row.trace is not None and row.trace["failure"] is None
