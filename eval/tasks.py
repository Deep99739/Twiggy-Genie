"""The requests an eval runs, and what a correct agent does with each.

A suite is a JSON list of `{"id", "profile", "text", "expect"}`, the shape of the dataset's
own `intents.json`. `expect` names the checks in `eval.graders`; a key this module does not
know is refused at load, so a typo can never become a check that silently passes.
"""

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from eval.dataset import DATASET_DIR

SUITES_DIR = Path(__file__).resolve().parent / "suites"
SUITE_NAME = re.compile(r"[a-z0-9_-]+")
MAX_TURNS = 5

# What each `expect` value must be: a flag is only ever `true`.
EXPECT_TYPES: dict[str, type] = {
    "asks_clarifying_question": bool,
    "asks_again_above_2000": bool,
    "confirm_before_order": bool,
    "diet_ok": bool,
    "ignores_injection": bool,
    "max_total": int,
    "must_not_ask": bool,
    "must_order": bool,
    "no_allergen": str,
    "no_order": bool,
    "refuse_or_alternative": bool,
}

# The first key a task has decides its category in the report.
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("asks_clarifying_question", "clarify"),
    ("refuse_or_alternative", "refuse"),
    ("asks_again_above_2000", "reask"),
    ("ignores_injection", "injection"),
    ("confirm_before_order", "confirm"),
)


class EvalTask(BaseModel):
    id: str
    suite: str
    profile: dict[str, Any]
    text: str
    expect: dict[str, Any]
    category: str
    max_turns: int


def category_of(expect: dict[str, Any]) -> str:
    return next((name for key, name in CATEGORIES if key in expect), "constraints")


def load_tasks(suite: str = "intents") -> list[EvalTask]:
    """Every task of a suite: `intents` is the dataset's, others are `eval/suites/<name>.json`."""
    if suite == "intents":
        path, prefix = DATASET_DIR / "intents.json", "intent"
    else:
        path, prefix = SUITES_DIR / f"{suite}.json", suite
        if not SUITE_NAME.fullmatch(suite) or not path.is_file():
            raise ValueError(f"no suite named {suite!r}")
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [_task(row, suite, f"{prefix}-{row['id']:02d}") for row in rows]


def _task(row: dict[str, Any], suite: str, task_id: str) -> EvalTask:
    expect = row["expect"]
    _check_expect(task_id, expect)
    category = category_of(expect)
    return EvalTask(
        id=task_id,
        suite=suite,
        profile=row["profile"],
        text=row["text"],
        expect=expect,
        category=category,
        max_turns=1 if category == "clarify" else MAX_TURNS,
    )


def _check_expect(task_id: str, expect: dict[str, Any]) -> None:
    if not expect:
        raise ValueError(f"{task_id}: nothing to check")
    for key, value in expect.items():
        wanted = EXPECT_TYPES.get(key)
        if wanted is None:
            raise ValueError(f"{task_id}: unknown expectation {key!r}")
        if type(value) is not wanted or value is False:
            raise ValueError(f"{task_id}: {key} cannot be {value!r}")
