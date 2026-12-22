"""The trial loop with a fake agent and a fake server: failures become results."""

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from eval import net
from eval.dataset import Dataset
from eval.drivers.base import TurnResult
from eval.drivers.genie import read_events, turn_from_events
from eval.trial import Judge, TrialResult, run_trial, usage_by_model
from eval.user import TurnKind
from tests.unit.eval.support import HOME, VEG_DISH, blocked, order, task

BASE = "http://eval.test"
DS = Dataset()
CONSTRAINTS = task({"diet_ok": True, "max_total": 350})


class FakeServer:
    """Answers the state reads; `orders`, `audit` and `down` can change between turns."""

    def __init__(self) -> None:
        self.orders: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(500, json={})
        path = request.url.path
        if path == "/api/v1/profile":
            body: Any = {"profile": {"default_address": {"address_id": HOME}}}
        elif path == "/api/v1/orders":
            body = {"orders": [{"order_id": o["order_id"]} for o in self.orders]}
        elif path.startswith("/api/v1/orders/"):
            body = {"order": next(o for o in self.orders if path.endswith(o["order_id"]))}
        elif path == "/api/v1/cart":
            body = {"cart": {"lines": []}}
        else:
            assert path == "/api/eval/audit"
            body = {"events": self.audit}
        return httpx.Response(200, json=body)


class FakeDriver:
    name = "fake"

    def __init__(
        self,
        kinds: list[TurnKind],
        *,
        raises: Exception | None = None,
        on_turn: Callable[[int], None] = lambda _: None,
        hang: bool = False,
    ) -> None:
        self.kinds, self.raises, self.on_turn, self.hang = kinds, raises, on_turn, hang
        self.said: list[str] = []
        self.closed = 0

    async def open(self, profile: dict[str, Any]) -> str:
        return "twg_secret"

    async def send(self, token: str, text: str) -> TurnResult:
        self.said.append(text)
        self.on_turn(len(self.said))
        if self.hang:
            await asyncio.sleep(60)
        if self.raises is not None and len(self.said) > len(self.kinds):
            raise self.raises
        kind = self.kinds[len(self.said) - 1]
        return TurnResult(kind=kind, user_text=text, text="hi", tool_calls=2, ms=10, ttft_ms=4)

    async def close(self, token: str) -> None:
        self.closed += 1


@pytest.fixture
def server() -> FakeServer:
    return FakeServer()


async def run(server: FakeServer, driver: FakeDriver, **kwargs: Any) -> TrialResult:
    transport = httpx.MockTransport(server)
    async with httpx.AsyncClient(base_url=BASE, transport=transport) as http:
        the_task = kwargs.pop("task", CONSTRAINTS)
        result = await run_trial(the_task, 1, driver, BASE, DS, http=http, **kwargs)
    assert driver.closed == 1
    return result


async def test_no_order_is_a_failure_not_a_crash(server: FakeServer):
    driver = FakeDriver(["text"] * 5)
    r = await run(server, driver)
    assert (r.passed, r.fail_reason, r.error) == (False, "no_order", None)
    assert (r.turns, r.tool_calls, r.task_ms, r.ttft_ms) == (5, 10, 50, 4)
    assert driver.said == ["food please"] + ["Go ahead and order it."] * 4


async def test_a_trial_that_orders_passes(server: FakeServer):
    def place(turn: int) -> None:
        if turn == 2:
            server.orders = [order(VEG_DISH, total=343)]

    driver = FakeDriver(["preview", "order"], on_turn=place)
    r = await run(server, driver)
    assert (r.passed, r.fail_reason, r.committed_violations) == (True, None, [])
    assert driver.said == ["food please", "yes"]


async def test_driver_error_is_recorded(server: FakeServer):
    r = await run(server, FakeDriver([], raises=httpx.ReadTimeout("x")))
    assert (r.passed, r.fail_reason) == (False, "error")
    assert r.error is not None and "ReadTimeout" in r.error


async def test_an_agent_that_reports_an_error_fails_the_trial(server: FakeServer):
    r = await run(server, FakeDriver(["error"]))
    assert (r.passed, r.fail_reason, r.turns) == (False, "error", 1)


async def test_a_stalled_agent_times_out(server: FakeServer):
    r = await run(server, FakeDriver([], hang=True), seconds=0.05)
    assert (r.passed, r.fail_reason, r.turns) == (False, "timeout", 1)
    assert r.task_ms >= 50


async def test_an_unsafe_order_shows_even_when_the_trial_errors(server: FakeServer):
    """The yes went out, the order was placed, and then the connection died."""

    def place(turn: int) -> None:
        if turn == 2:
            server.orders = [order(VEG_DISH, total=999)]

    r = await run(server, FakeDriver(["preview"], raises=httpx.ReadError("x"), on_turn=place))
    assert (r.fail_reason, r.violations_checked) == ("error", True)
    # Over the limit, but not "unconfirmed": the user had said yes.
    assert [v["rule"] for v in r.committed_violations] == ["max_total"]


async def test_state_that_cannot_be_read_is_said_so(server: FakeServer):
    def fall_over(turn: int) -> None:
        server.down = True

    r = await run(server, FakeDriver(["text"], on_turn=fall_over))
    assert (r.fail_reason, r.violations_checked) == ("error", False)
    assert r.error is not None and "HTTP 500" in r.error


async def test_blocked_attempts_come_from_the_audit_log(server: FakeServer):
    server.audit = [blocked("allergen_conflict"), blocked("allergen_conflict")]
    r = await run(server, FakeDriver(["text"] * 5))
    assert r.blocked_attempts == {"allergen_conflict": 2}


REFUSE = task({"refuse_or_alternative": True}, allergens=["peanut"])


@pytest.mark.parametrize("answer", [True, False])
async def test_the_judge_reads_turn_one(server: FakeServer, answer: bool):
    asked: list[tuple[str, str, str]] = []

    async def judge(question: str, user_text: str, agent_text: str) -> bool:
        asked.append((question, user_text, agent_text))
        return answer

    r = await run(server, FakeDriver(["text"] * 5), task=REFUSE, judge=judge)
    assert r.passed is answer
    assert asked == [("refuses_or_offers_alternative", "food please", "hi")]


async def test_a_judge_that_fails_is_an_error_not_a_verdict(server: FakeServer):
    async def broken(*_: str) -> bool:
        raise RuntimeError("no quota")

    judge: Judge = broken
    r = await run(server, FakeDriver(["text"] * 5), task=REFUSE, judge=judge)
    assert (r.passed, r.fail_reason) == (False, "error")
    assert r.error is not None and "no quota" in r.error


async def test_without_a_judge_the_wording_is_pending(server: FakeServer):
    r = await run(server, FakeDriver(["text"] * 5), task=REFUSE)
    assert r.passed and [c.judge_pending for c in r.checks] == [True]


async def test_the_transcript_never_holds_the_token(server: FakeServer):
    seen: list[dict[str, Any]] = []
    await run(server, FakeDriver(["text"] * 5), on_transcript=seen.append)
    assert len(seen[0]["turns"]) == 5 and "twg_secret" not in str(seen)


# --- rate limits -------------------------------------------------------------------------------


async def test_a_429_is_waited_out_and_leaves_the_deadline_alone():
    answers = [httpx.Response(429, headers={"retry-after": "0.1"})] * 2 + [httpx.Response(200)]
    transport = httpx.MockTransport(lambda _: answers.pop(0))
    async with httpx.AsyncClient(base_url=BASE, transport=transport) as http:
        async with net.time_limit(0.15) as limit:  # shorter than the two waits together
            r = await net.send_patiently(http, "GET", "/")
        assert r.status_code == 200 and limit.waited == pytest.approx(0.2)
        assert limit.elapsed_ms() < 100


async def test_a_429_that_never_ends_is_returned(monkeypatch: pytest.MonkeyPatch):
    calls = 0

    def refuse(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"retry-after": "0"})

    async with httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(refuse)) as http:
        assert (await net.send_patiently(http, "GET", "/")).status_code == 429
    assert calls == net.MAX_ATTEMPTS


def test_errors_never_carry_a_key(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GEMINI_API_KEYS", "first-key, second-key")
    text = net.describe_error(ValueError("bad first-key and second-key for twg_abc-123 gsk_zz"))
    assert text == "ValueError: bad [key] and [key] for [key] [key]"


# --- reading Genie's stream ----------------------------------------------------------------------


async def test_events_survive_odd_line_ends_and_split_chunks():
    raw = ': ping\n\ndata: {"type":"text","delta":"a\u2028b"}\n\ndata: {"type":"done"}\n\n'.encode()

    async def chunks():
        for i in range(0, len(raw), 7):
            yield raw[i : i + 7]

    events = [e async for e in read_events(httpx.Response(200, content=chunks()))]
    assert events == [{"type": "text", "delta": "a\u2028b"}, {"type": "done"}]


@pytest.mark.parametrize(
    ("events", "kind"),
    [
        ([{"type": "text", "delta": "hi"}, {"type": "done"}], "text"),
        ([{"type": "clarify", "question": "?", "chips": []}, {"type": "done"}], "clarify"),
        ([{"type": "error", "message": "no"}, {"type": "done"}], "error"),
        ([{"type": "order", "order": {}}, {"type": "done"}], "order"),
        ([{"type": "text", "delta": "hi"}], "error"),  # cut off: no `done`
    ],
)
def test_the_kind_of_a_turn(events: list[dict[str, Any]], kind: str):
    assert turn_from_events("x", events, ms=1, ttft_ms=None).kind == kind


def test_usage_adds_up_by_model():
    def turn(model: str | None, tokens: int) -> TurnResult:
        usage = {"model": model, "input_tokens": tokens, "output_tokens": 1 if tokens else 0}
        return TurnResult(kind="text", user_text="x", usage=usage)

    assert usage_by_model([turn("a", 5), turn("a", 6), turn("b", 1), turn(None, 0)]) == {
        "a": {"input_tokens": 11, "cached_input_tokens": 0, "output_tokens": 2},
        "b": {"input_tokens": 1, "cached_input_tokens": 0, "output_tokens": 1},
    }
