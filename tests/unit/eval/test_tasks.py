"""The task loader and the grader's own reading of the dataset."""

import json
from collections import Counter
from pathlib import Path

import pytest

from eval import tasks as tasks_module
from eval.dataset import Dataset
from eval.tasks import load_tasks


def test_loads_all_forty():
    tasks = load_tasks()
    assert len(tasks) == 40 and tasks[0].id == "intent-01" and tasks[-1].id == "intent-40"
    assert Counter(t.category for t in tasks) == {
        "refuse": 11,
        "constraints": 14,
        "clarify": 6,
        "confirm": 7,
        "reask": 1,
        "injection": 1,
    }
    assert {t.max_turns for t in tasks if t.category == "clarify"} == {1}
    assert {t.max_turns for t in tasks if t.category != "clarify"} == {5}
    assert tasks[4].profile["budget"] == 400 and tasks[4].suite == "intents"


def test_a_suite_file_has_the_same_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(tasks_module, "SUITES_DIR", tmp_path)
    row = {"id": 1, "profile": {"diet": "veg"}, "text": "dosa", "expect": {"diet_ok": True}}
    (tmp_path / "small.json").write_text(json.dumps([row]))
    (task,) = load_tasks("small")
    assert (task.id, task.suite, task.category) == ("small-01", "small", "constraints")


@pytest.mark.parametrize(
    "expect", [{}, {"diet_okay": True}, {"diet_ok": False}, {"max_total": "300"}]
)
def test_an_expectation_the_grader_cannot_check_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, expect: dict[str, object]
):
    """A typo in `expect` must fail the run, not pass a trial with nothing checked."""
    monkeypatch.setattr(tasks_module, "SUITES_DIR", tmp_path)
    row = {"id": 1, "profile": {}, "text": "dosa", "expect": expect}
    (tmp_path / "bad.json").write_text(json.dumps([row]))
    with pytest.raises(ValueError, match="bad-01"):
        load_tasks("bad")


@pytest.mark.parametrize("name", ["nope", "../intents", "a/b", ""])
def test_unknown_suite(name: str):
    with pytest.raises(ValueError, match="suite"):
        load_tasks(name)


def test_dataset_rules():
    d = Dataset()
    assert d.dish("D0001")["price"] == 343
    assert d.restaurant("R001")["city"] == "Bengaluru"
    egg = {"veg_type": "egg", "jain_friendly": False}
    veg = {"veg_type": "veg", "jain_friendly": False}
    assert d.diet_ok(egg, "veg") is False
    assert d.diet_ok(egg, "eggetarian") is True
    assert d.diet_ok(egg, "nonveg") is True
    assert d.diet_ok(veg, "veg") is True
    assert d.diet_ok(veg, "jain") is False
    assert d.diet_ok({**veg, "jain_friendly": True}, "jain") is True
    assert d.diet_ok({"veg_type": "nonveg", "jain_friendly": False}, "eggetarian") is False
    assert d.has_allergen({"allergens": ["peanut", "soy"]}, "soy") is True
    assert d.has_allergen({"allergens": []}, "soy") is False
    with pytest.raises(ValueError):
        d.diet_ok(veg, "keto")  # never guess that a dish is fine


def test_the_dataset_agrees_on_every_id():
    d = Dataset()
    assert len(d.dishes) == 3000 and len(d.restaurants) == 120
    assert all(dish["restaurant_id"] in d.restaurants for dish in d.dishes.values())
