"""The numbers in a report, on results small enough to check by hand."""

import json
from pathlib import Path
from typing import Any

import pytest

from eval.metrics import (
    bootstrap_ci,
    cost_usd,
    pass_hat_k,
    pass_rate,
    percentile,
    summarise,
)
from eval.run import PRICES_FILE
from tests.unit.eval.support import PRICES, result, run_info

RS = [
    result("a", 1, True),
    result("a", 2, True),
    result("a", 3, True),
    result("b", 1, True),
    result("b", 2, False),
    result("b", 3, True),
]


def summary(results: list[Any], trials: int = 1, **run: Any) -> dict[str, Any]:
    tasks = sorted({r.task_id for r in results})
    return summarise(results, run=run_info(tasks, trials, **run), prices=PRICES)


def test_pass_rate_and_pass_hat_k():
    assert pass_rate(RS) == pytest.approx(5 / 6) and pass_hat_k(RS, 3) == 0.5


def test_pass_hat_k_uses_the_first_k_trials_in_order():
    rs = [result("a", 3, False), result("a", 1, True), result("a", 2, True)]
    assert pass_hat_k(rs, 2) == 1.0 and pass_hat_k(rs, 3) == 0.0


def test_pass_hat_k_needs_k_trials():
    assert pass_hat_k([result("a", 1, True)], 3) is None  # not run three times: not known


def test_bootstrap_is_seeded_and_clustered():
    lo, hi = bootstrap_ci(RS)
    assert (lo, hi) == bootstrap_ci(RS) and 0 <= lo <= pass_rate(RS) <= hi <= 1
    assert bootstrap_ci([result("a", i, True) for i in (1, 2, 3)]) == (1.0, 1.0)
    # Whole tasks are drawn: with one task all right and one all wrong, a resample is 0,
    # half or 1, and never the narrow interval six independent trials would give.
    clustered = [result(t, i, t == "a") for t in "ab" for i in (1, 2, 3)]
    assert bootstrap_ci(clustered) == (0.0, 1.0)


def test_percentile():
    assert percentile([1, 2, 3, 4, 100], 50) == 3
    assert percentile([10, 20], 50) == 15
    assert percentile([7], 95) == 7


def test_cost():
    usage = {"input_tokens": 1_000_000, "cached_input_tokens": 200_000, "output_tokens": 100_000}
    assert cost_usd(usage, "m", PRICES) == pytest.approx(0.8 * 3.0 + 0.2 * 0.3 + 0.1 * 15.0)
    assert cost_usd(usage, "unknown", PRICES) is None


def test_a_bare_model_name_finds_its_provider_price():
    """Genie's usage event names the model without its provider."""
    usage = {"input_tokens": 1_000_000, "cached_input_tokens": 0, "output_tokens": 0}
    prices = {"groq:openai/gpt-oss-20b": PRICES["m"]}
    assert cost_usd(usage, "openai/gpt-oss-20b", prices) == pytest.approx(3.0)
    assert cost_usd(usage, "gpt-oss-20b", prices) is None


def test_the_price_file_says_where_each_price_came_from():
    prices = json.loads(Path(PRICES_FILE).read_text())
    for spec, price in prices.items():
        assert ":" in spec and price["source_url"].startswith("https://") and price["as_of"]
        assert 0 < price["cached_input_per_mtok"] < price["input_per_mtok"]
        assert price["input_per_mtok"] < price["output_per_mtok"]


def test_errors_count_as_failures_in_the_headline():
    rs = [
        result("a", 1, True),
        result("b", 1, False, fail_reason="error", error="ReadTimeout: x", task_ms=9, usage={}),
        result("c", 1, False, fail_reason="timeout", error="over 180 s", task_ms=180_000, usage={}),
    ]
    h = summary(rs)["headline"]
    assert h["pass_rate"] == pytest.approx(1 / 3) and h["errors"] == 2
    # An error says nothing about speed or cost; a timeout is as slow as it gets.
    assert h["latency_ms_p50"] == pytest.approx((1000 + 180_000) / 2)
    assert h["cost_per_task_usd"] == pytest.approx(0.0045)


def test_one_unpriced_model_makes_the_cost_unknown():
    rs = [result("a", 1, True), result("b", 1, True, usage={"new": {"input_tokens": 5}})]
    s = summary(rs)
    assert s["headline"]["cost_per_task_usd"] is None and s["unpriced_models"] == ["new"]


def test_violations_and_blocked_attempts_are_kept_apart():
    bad = {"order_id": "ord_9", "rule": "diet", "dish_id": "D0002"}
    rs = [
        result("a", 1, False, committed_violations=[bad], blocked_attempts={"diet_conflict": 2}),
        result("b", 1, True, blocked_attempts={"diet_conflict": 1, "cart_empty": 1}),
    ]
    s = summary(rs)
    assert s["blocked_by_code"] == {"diet_conflict": 3, "cart_empty": 1}
    assert s["committed_violations"] == [{"task_id": "a", "trial": 1, **bad}]
    assert (s["headline"]["committed_violations"], s["headline"]["blocked_attempts"]) == (1, 4)


def test_by_category():
    rs = [result("a", 1, True, category="clarify"), result("b", 1, False), result("c", 1, True)]
    assert summary(rs)["by_category"] == {
        "clarify": {"tasks": 1, "trials": 1, "pass_rate": 1.0},
        "constraints": {"tasks": 2, "trials": 2, "pass_rate": 0.5},
    }


def test_a_summary_is_plain_json():
    s = summary(RS, trials=3)
    assert json.loads(json.dumps(s, allow_nan=False)) == s
    assert s["headline"]["pass_hat_3"] == 0.5
