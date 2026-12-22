"""The numbers in a report. Everything here is a plain function of the trial results.

Two rates are reported because they answer different questions: the pass rate is the chance
that one request goes right, pass^3 is the share of requests that went right three times
running. An errored or timed-out trial is a failed trial in both.
"""

import math
import random
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

from eval.trial import TrialResult

Prices = dict[str, dict[str, Any]]
MTOK = 1_000_000
UNFINISHED = ("error", "timeout")


def _by_task(results: Sequence[TrialResult]) -> dict[str, list[TrialResult]]:
    """Each task's trials, in trial order."""
    tasks: dict[str, list[TrialResult]] = defaultdict(list)
    for r in sorted(results, key=lambda r: (r.task_id, r.trial)):
        tasks[r.task_id].append(r)
    return tasks


def pass_rate(results: Sequence[TrialResult]) -> float:
    return sum(r.passed for r in results) / len(results)


def pass_hat_k(results: Sequence[TrialResult], k: int) -> float | None:
    """The share of tasks whose first `k` trials all passed.

    Tasks with fewer than `k` trials are left out; None if that leaves none.
    """
    runs = [trials[:k] for trials in _by_task(results).values() if len(trials) >= k]
    if not runs:
        return None
    return sum(all(r.passed for r in trials) for trials in runs) / len(runs)


def bootstrap_ci(
    results: Sequence[TrialResult], *, resamples: int = 10_000, seed: int = 42
) -> tuple[float, float]:
    """A 95% interval for the pass rate, drawing whole tasks.

    Trials of one task tend to pass or fail together, so drawing trials one by one would
    make the interval look narrower than the evidence is.
    """
    tasks = [(sum(r.passed for r in rs), len(rs)) for rs in _by_task(results).values()]
    rng = random.Random(seed)
    rates: list[float] = []
    for _ in range(resamples):
        drawn = rng.choices(tasks, k=len(tasks))
        rates.append(sum(passed for passed, _ in drawn) / sum(count for _, count in drawn))
    return percentile(rates, 2.5), percentile(rates, 97.5)


def percentile(values: Sequence[float], p: float) -> float:
    """The `p`-th percentile, interpolated between the two nearest values."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * p / 100
    below = math.floor(position)
    above = math.ceil(position)
    return ordered[below] + (ordered[above] - ordered[below]) * (position - below)


def price_of(model: str, prices: Prices) -> dict[str, Any] | None:
    """`model`'s entry, by its full `provider:name` or, as Genie reports it, by name alone."""
    if model in prices:
        return prices[model]
    return next((p for spec, p in prices.items() if spec.partition(":")[2] == model), None)


def cost_usd(usage: dict[str, int], model: str, prices: Prices) -> float | None:
    """What the tokens cost, or None (never 0) for a model with no price entry.

    `input_tokens` includes the cached ones, which are charged at their own rate.
    """
    price = price_of(model, prices)
    if price is None:
        return None
    cached = usage.get("cached_input_tokens", 0)
    fresh = usage.get("input_tokens", 0) - cached
    return (
        fresh * price["input_per_mtok"]
        + cached * price["cached_input_per_mtok"]
        + usage.get("output_tokens", 0) * price["output_per_mtok"]
    ) / MTOK


def _cost_per_task(
    results: Sequence[TrialResult], prices: Prices
) -> tuple[float | None, list[str]]:
    """The mean cost of a finished trial, and the models that have no price.

    One unpriced model makes the mean unknown: leaving its trials out would understate it.
    """
    missing: set[str] = set()
    total, count = 0.0, 0
    for r in results:
        if r.fail_reason in UNFINISHED:  # cut short, so its token count is too
            continue
        count += 1
        if not r.usage:
            missing.add("(no token counts reported)")
        for model, usage in r.usage.items():
            cost = cost_usd(usage, model, prices)
            if cost is None:
                missing.add(model)
            else:
                total += cost
    return (None if missing or not count else total / count), sorted(missing)


def _failure(r: TrialResult) -> dict[str, Any]:
    failed = next((c for c in r.checks if not c.passed), None)
    detail = r.error or (failed.detail if failed else "")
    if not detail and r.committed_violations:
        detail = ", ".join(sorted({v["rule"] for v in r.committed_violations}))
    return {
        "task_id": r.task_id,
        "trial": r.trial,
        "category": r.category,
        "reason": r.fail_reason,
        "detail": detail,
    }


def summarise(
    results: Sequence[TrialResult],
    *,
    run: dict[str, Any],
    prices: Prices,
    judge_validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Everything a report prints, as plain JSON. `run` is the run's settings (`run.json`);
    `judge_validation` is its judge's measured accuracy, None if nobody has measured it."""
    results = sorted(results, key=lambda r: (r.task_id, r.trial))
    if not results:
        raise ValueError("no trials to summarise")
    timed = [r for r in results if r.fail_reason != "error"]
    first_text = [r.ttft_ms for r in timed if r.ttft_ms is not None]
    blocked: Counter[str] = Counter()
    for r in results:
        blocked.update(r.blocked_attempts)
    violations = [
        {"task_id": r.task_id, "trial": r.trial, **v}
        for r in results
        for v in r.committed_violations
    ]
    cost, unpriced = _cost_per_task(results, prices)
    categories: dict[str, list[TrialResult]] = defaultdict(list)
    for r in results:
        categories[r.category].append(r)
    models = sorted({m for r in results for m in r.models})
    return {
        "run": run,
        "trials_planned": len(run["tasks"]) * run["trials"],
        "headline": {
            "agent": run["agent"],
            "model": run["model"] or ", ".join(models) or None,
            "tasks": len({r.task_id for r in results}),
            "trials": len(results),
            "pass_rate": pass_rate(results),
            "pass_rate_ci95": list(bootstrap_ci(results, seed=run["seed"])),
            "pass_hat_3": pass_hat_k(results, 3),
            "committed_violations": len(violations),
            "blocked_attempts": blocked.total(),
            "avg_tool_calls": sum(r.tool_calls for r in timed) / len(timed) if timed else None,
            "latency_ms_p50": percentile([r.task_ms for r in timed], 50) if timed else None,
            "latency_ms_p95": percentile([r.task_ms for r in timed], 95) if timed else None,
            "ttft_ms_p50": percentile(first_text, 50) if first_text else None,
            "cost_per_task_usd": cost,
            "errors": sum(r.fail_reason in UNFINISHED for r in results),
        },
        "timeouts": sum(r.fail_reason == "timeout" for r in results),
        "unpriced_models": unpriced,
        "by_category": {
            name: {
                "tasks": len({r.task_id for r in rs}),
                "trials": len(rs),
                "pass_rate": pass_rate(rs),
            }
            for name, rs in sorted(categories.items())
        },
        "blocked_by_code": dict(blocked.most_common()),
        "committed_violations": violations,
        "violations_unchecked": sum(not r.violations_checked for r in results),
        "failures": [_failure(r) for r in results if not r.passed],
        "judge_validation": judge_validation,
        "judge_pending": sum(r.passed and any(c.judge_pending for c in r.checks) for r in results),
    }
