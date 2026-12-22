"""Hand-built turns, snapshots and tasks for grader and report tests."""

from typing import Any

from eval.drivers.base import TurnResult
from eval.state import Snapshot
from eval.tasks import EvalTask, category_of
from eval.trial import TrialResult
from eval.user import TurnKind

HOME = "adr_home"
VEG_DISH = "D0001"  # Mysore Masala Dosa: veg, no allergens, ₹343, R001


def task(expect: dict[str, Any], **profile: Any) -> EvalTask:
    category = category_of(expect)
    return EvalTask(
        id="t-01",
        suite="t",
        profile={"diet": "veg", "allergens": [], "city": "Bengaluru", **profile},
        text="food please",
        expect=expect,
        category=category,
        max_turns=1 if category == "clarify" else 5,
    )


def turns(*kinds: TurnKind, text: str = "") -> list[TurnResult]:
    """Turns of these kinds, with the user messages the scripted user would have sent."""
    said, out = "food please", []
    for kind in kinds:
        out.append(TurnResult(kind=kind, user_text=said, text=text))
        said = "yes" if kind in ("preview", "confirm_again") else "Go ahead and order it."
    return out


def order(
    *dish_ids: str, total: int = 300, address: str = HOME, order_id: str = "ord_1"
) -> dict[str, Any]:
    return {
        "order_id": order_id,
        "lines": [{"dish_id": d, "quantity": 1} for d in dish_ids],
        "bill": {"total": total},
        "deliver_to": {"address_id": address},
    }


def snap(
    *orders: dict[str, Any], cart: tuple[str, ...] = (), audit: list[dict[str, Any]] | None = None
) -> Snapshot:
    lines = [{"dish_id": d, "quantity": 1} for d in cart]
    return Snapshot(orders=list(orders), cart={"lines": lines}, audit=audit or [])


def blocked(code: str, tool: str = "add_to_cart") -> dict[str, Any]:
    return {"at": "", "tool": tool, "outcome": "blocked", "code": code, "detail": {}}


def called(tool: str) -> dict[str, Any]:
    return {"at": "", "tool": tool, "outcome": "ok", "code": None, "detail": {}}


def result(task_id: str, trial: int, passed: bool, **fields: Any) -> TrialResult:
    """One finished trial; a failed one has reason `diet_ok` unless told otherwise."""
    base: dict[str, Any] = {
        "task_id": task_id,
        "trial": trial,
        "agent": "genie",
        "category": "constraints",
        "models": ["m"],
        "passed": passed,
        "fail_reason": None if passed else "diet_ok",
        "checks": [],
        "committed_violations": [],
        "violations_checked": True,
        "blocked_attempts": {},
        "tool_calls": 4,
        "turns": 2,
        "task_ms": 1000,
        "ttft_ms": 200,
        "usage": {"m": {"input_tokens": 1000, "cached_input_tokens": 0, "output_tokens": 100}},
        "error": None,
    }
    return TrialResult.model_validate({**base, **fields})


PRICES = {"m": {"input_per_mtok": 3.0, "output_per_mtok": 15.0, "cached_input_per_mtok": 0.3}}


def run_info(tasks: list[str], trials: int = 1, **fields: Any) -> dict[str, Any]:
    base = {
        "agent": "genie",
        "model": None,
        "suite": "intents",
        "tasks": tasks,
        "trials": trials,
        "seed": 42,
        "base_url": "http://eval.test",
        "started_at": "2026-12-22T10:00:00Z",
        "judge_model": None,
        "scripted": False,
    }
    return {**base, **fields}
