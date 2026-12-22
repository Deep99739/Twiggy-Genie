"""The Genie driver's reading of a stream, and that the harness stays apart from the app."""

import re
from pathlib import Path
from typing import Any

from eval.drivers.genie import reply_text

EVAL = Path(__file__).resolve().parents[3] / "eval"


def text(delta: str) -> dict[str, Any]:
    return {"type": "text", "delta": delta}


def test_a_reply_that_broke_off_is_not_part_of_what_was_said():
    call = {"type": "tool_start", "id": "c1", "name": "view_cart", "input": {}}
    events = [text("Look"), text("ing. "), call, text("Every match"), {"type": "retract"}]
    assert reply_text(events) == "Looking. "
    assert reply_text([*events, text("Every match "), text("has egg.")]) == (
        "Looking. Every match has egg."
    )
    assert reply_text([]) == ""


def test_the_harness_never_imports_the_app_it_grades():
    importing = re.compile(r"^\s*(from|import)\s+twiggy\b", re.MULTILINE)
    found = [p.name for p in EVAL.rglob("*.py") if importing.search(p.read_text("utf-8"))]
    assert found == []
