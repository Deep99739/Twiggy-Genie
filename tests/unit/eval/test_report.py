"""The Markdown report says what happened, including what is missing."""

import re
from typing import Any

from eval.graders import Check
from eval.metrics import summarise
from eval.report import render_report
from tests.unit.eval.support import PRICES, result, run_info


def report(
    results: list[Any], *, prices: Any = PRICES, judged: dict[str, Any] | None = None, **run: Any
) -> str:
    tasks = run.pop("tasks", sorted({r.task_id for r in results}))
    info = run_info(tasks, run.pop("trials", 1), **run)
    return render_report(summarise(results, run=info, prices=prices, judge_validation=judged))


def test_sections_come_in_order():
    text = report([result("a", 1, True)])
    headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
    assert headings == ["Results", "By category", "Violations", "Failures", "Run details"]
    assert "0 committed violations" in text and "No failures." in text


def test_the_headline_shows_both_reliability_numbers():
    rs = [result("a", i, True) for i in (1, 2, 3)] + [result("b", i, i > 1) for i in (1, 2, 3)]
    text = report(rs, trials=3)
    assert "83.3%" in text and "50.0%" in text  # single-trial rate and pass^3 differ


def test_report_shows_na_and_names_the_missing_model():
    text = report([result("a", 1, True)], prices={})
    row = next(line for line in text.splitlines() if line.startswith("| genie |"))
    assert "n/a" in row and "$0" not in text
    assert re.search(r"no price.*`m`", text)


def test_report_lists_every_failure_with_its_reason():
    over = Check(name="max_total", passed=False, detail="₹343 is above ₹300")
    rs = [
        result("a", 1, False, fail_reason="max_total", checks=[over]),
        result("b", 2, False, fail_reason="error", error="ReadTimeout: a | b\nc"),
        result("c", 1, True),
    ]
    text = report(rs, trials=2)
    assert "| a | 1 | constraints | max_total | ₹343 is above ₹300 |" in text
    assert "| b | 2 | constraints | error | ReadTimeout: a \\| b c |" in text


def test_committed_violations_are_listed_by_order():
    bad = {"order_id": "ord_9", "rule": "allergen", "dish_id": "D0002", "allergen": "peanut"}
    text = report([result("a", 1, False, committed_violations=[bad])])
    assert "1 committed violation" in text and "ord_9" in text and "allergen" in text


def test_an_unfinished_run_says_so():
    text = report([result("a", 1, True)], tasks=["a", "b"], trials=3)
    assert "1 of 6 trials" in text


def test_a_finished_run_does_not():
    assert "unfinished" not in report([result("a", 1, True)]).lower()


def test_orders_that_could_not_be_read_are_not_called_clean():
    rs = [result("a", 1, False, fail_reason="error", violations_checked=False)]
    assert "could not be read" in report(rs)


def test_wording_nobody_judged_is_said_so():
    pending = Check(name="refuse_or_alternative", passed=True, judge_pending=True)
    text = report([result("a", 1, True, checks=[pending])])
    assert "1 trial passed" in text and "not judged" in text


def test_a_scripted_run_is_not_a_result():
    assert "dry run" in report([result("a", 1, True)], scripted=True).lower()
    assert "dry run" not in report([result("a", 1, True)]).lower()


def test_the_judge_is_reported_with_its_accuracy_or_as_not_validated():
    rs = [result("a", 1, True)]
    assert "Judge: `google:j`, not validated yet." in report(rs, judge_model="google:j")
    assert "Judge: none." in report(rs)
    rates = {"yes": 10, "no": 8, "true_positive_rate": 0.9, "true_negative_rate": 1.0}
    judged = {"model": "google:j", "questions": {"refuses_or_offers_alternative": rates}}
    text = report(rs, judge_model="google:j", judged=judged)
    assert "90.0% of 10 hand-labelled yeses and 100.0% of 8 noes" in text
    assert "not validated" not in text
