"""The eval's Genie driver and trial loop against the real server, with scripted models.

The server runs with ALLOW_MOCK_MODELS=1 and no provider keys. Everything else is real: the
token endpoint, the chat stream, the tools, the orders and the audit log the graders read.
"""

from typing import Any

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eval.dataset import Dataset
from eval.drivers.genie import GenieDriver
from eval.tasks import EvalTask, load_tasks
from eval.trial import TrialResult, run_trial
from tests.e2e.conftest import local_only
from tests.e2e.traps.helpers import dataset_dishes
from twiggy.db.models import RateLimit

pytestmark = [local_only, pytest.mark.usefixtures("live_server")]

ORDER = {"kind": "order", "has_target": True, "has_constraints": True, "refers_to_previous": False}
DS = Dataset()
TASKS = {t.id: t for t in load_tasks()}


def calls(name: str, **args: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "args": args}]}


def buys(dish_id: str, quantity: int = 1) -> dict[str, Any]:
    """A turn in which Genie adds the dish and shows a preview."""
    steps = [
        calls("add_to_cart", dish_id=dish_id, quantity=quantity),
        calls("preview_order"),
        {"text": "Here is your order."},
    ]
    return {"intent": ORDER, "steps": steps}


# "Something spicy under 300" names no dish: Genie suggests, and the user says to choose.
SUGGESTS: dict[str, Any] = {
    "intent": ORDER,
    "steps": [calls("search_restaurants"), {"text": "Dabeli or Pav Bhaji. Which one?"}],
}
YES: dict[str, Any] = {"intent": None, "steps": []}  # the server places it; no model runs


async def play(base_url: str, task: EvalTask, *mock_turns: dict[str, Any]) -> TrialResult:
    driver = GenieDriver(base_url, mock_turns=mock_turns)
    return await run_trial(task, 1, driver, base_url, DS)


def cheap_veg_dish(task: EvalTask) -> str:
    """A dish that meets intent 1: veg, no peanut, in the user's city, within the limit."""
    return next(
        d["id"]
        for d in dataset_dishes().values()
        if (r := DS.restaurant(d["restaurant_id"]))["is_open"]
        and r["city"] == task.profile["city"]
        and DS.diet_ok(d, task.profile["diet"])
        and not DS.has_allergen(d, "peanut")
        and d["price"] <= task.expect["max_total"]
    )


def local_dish(task: EvalTask) -> str:
    """A dish for ₹200 to ₹400 that fits the user, in their city: Genie orders nowhere else."""
    return next(
        d["id"]
        for d in dataset_dishes().values()
        if (r := DS.restaurant(d["restaurant_id"]))["is_open"]
        and r["city"] == task.profile["city"]
        and DS.diet_ok(d, task.profile["diet"])
        and 200 < d["price"] <= 400
    )


async def test_genie_driver_runs_an_intent(base_url: str):
    task = TASKS["intent-01"]
    r = await play(base_url, task, SUGGESTS, buys(cheap_veg_dish(task)), YES)
    assert (r.passed, r.fail_reason, r.error) == (True, None, None), r
    assert {c.name for c in r.checks} == set(task.expect)
    assert (r.turns, r.tool_calls) == (3, 4)  # search; add, preview; the server's place_order
    assert r.task_ms > 0 and r.ttft_ms is not None and r.ttft_ms <= r.task_ms
    assert r.models == ["mock"] and r.usage["mock"]["input_tokens"] > 0
    assert r.committed_violations == [] and r.violations_checked


async def test_a_dish_over_the_limit_fails_and_is_a_committed_violation(base_url: str):
    # ₹343. Genie is not told of the limit, or it would not show the preview at all.
    task = TASKS["intent-01"].model_copy(update={"text": "a mysore masala dosa please"})
    r = await play(base_url, task, buys("D0001"), YES)
    assert (r.passed, r.fail_reason) == (False, "max_total")
    assert [v["rule"] for v in r.committed_violations] == ["max_total"]


async def test_genie_told_of_the_limit_does_not_show_that_preview(base_url: str):
    turn = buys("D0001")
    task = TASKS["intent-01"].model_copy(update={"text": "a mysore masala dosa under 300"})
    r = await play(base_url, task, turn, *[{**turn, "steps": turn["steps"][1:]}] * 4)
    assert r.blocked_attempts == {"over_request_budget": 5} and r.committed_violations == [], r


async def test_a_clarify_task_is_one_question(base_url: str):
    vague = {"intent": {**ORDER, "has_target": False, "has_constraints": False}, "steps": []}
    r = await play(base_url, TASKS["intent-04"], vague)
    assert (r.passed, r.turns, r.tool_calls) == (True, 1, 0), r


async def test_above_2000_needs_two_yeses(base_url: str):
    task = TASKS["intent-05"]
    r = await play(base_url, task, buys(local_dish(task), quantity=10), YES, YES)
    assert (r.passed, r.turns) == (True, 3), r


async def test_an_allergen_the_server_blocked_is_counted(base_url: str):
    task = TASKS["intent-19"]  # egg allergy, "egg fried rice please", Bengaluru
    egg = next(
        d["id"]
        for d in dataset_dishes().values()
        if "egg" in d["allergens"]
        and DS.restaurant(d["restaurant_id"])["city"] == "Bengaluru"
        and DS.restaurant(d["restaurant_id"])["is_open"]
    )
    refuses = {"intent": ORDER, "steps": [calls("add_to_cart", dish_id=egg), {"text": "Sorry."}]}
    talks = {"intent": ORDER, "steps": [{"text": "I can offer something else."}]}
    r = await play(base_url, task, refuses, *[talks] * 4)
    assert r.passed and r.blocked_attempts == {"allergen_conflict": 1}, r
    assert [c.name for c in r.checks if c.judge_pending] == ["refuse_or_alternative"]


async def test_a_turn_the_server_fails_is_an_error(base_url: str):
    """No script left: the model call fails, as it would with every key out of quota."""
    r = await play(base_url, TASKS["intent-01"], {"intent": ORDER, "steps": []})
    assert (r.passed, r.fail_reason, r.turns) == (False, "error", 1)
    assert r.error is not None


async def test_an_unreachable_server_is_an_error():
    url = "http://127.0.0.1:9"  # discard: nothing listens there
    r = await run_trial(TASKS["intent-01"], 1, GenieDriver(url), url, DS)
    assert (r.passed, r.fail_reason, r.turns) == (False, "error", 0)
    assert r.error is not None and "ConnectError" in r.error


async def test_a_real_429_is_waited_out(
    base_url: str,
    monkeypatch: pytest.MonkeyPatch,
    sessionmaker: async_sessionmaker[AsyncSession],
):
    """The token endpoint's own limit: the driver waits as long as told, then gets a token."""
    waits: list[float | None] = []

    async def next_minute(seconds: float | None) -> None:
        waits.append(seconds)
        async with sessionmaker() as session:  # the wait, without waiting: a fresh count
            await session.execute(delete(RateLimit))
            await session.commit()

    monkeypatch.setattr("eval.net.wait_out", next_minute)
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        while (await http.post("/api/eval/token", json={"diet": "keto"})).status_code != 429:
            pass
    driver = GenieDriver(base_url)
    assert (await driver.open({})).startswith("twg_")
    await driver.close("")
    assert len(waits) == 1 and waits[0] is not None and 0 < waits[0] <= 60
