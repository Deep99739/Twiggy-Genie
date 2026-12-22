"""The Markdown report of one run, from its summary alone.

A number that is not known prints as `n/a` with the reason below the table, never as 0.
"""

from collections.abc import Iterable, Sequence
from typing import Any

HEADLINE = (
    "Agent",
    "Model",
    "Tasks",
    "Trials",
    "Pass rate (95% interval)",
    "pass^3",
    "Committed violations",
    "Blocked attempts",
    "Avg tool calls",
    "Latency p50 / p95",
    "First text p50",
    "Cost per task",
    "Errors",
)


def render_report(summary: dict[str, Any]) -> str:
    run = summary["run"]
    parts = [
        f"# Eval: {run['agent']} on `{run['suite']}`",
        *_warnings(summary),
        "## Results",
        _headline(summary["headline"]),
        *_notes(summary),
        "## By category",
        _table(
            ("Category", "Tasks", "Trials", "Pass rate"),
            (
                (name, c["tasks"], c["trials"], _percent(c["pass_rate"]))
                for name, c in summary["by_category"].items()
            ),
        ),
        "## Violations",
        *_violations(summary),
        "## Failures",
        _failures(summary["failures"]),
        "## Run details",
        _details(summary),
    ]
    return "\n\n".join(parts) + "\n"


# --- sections ------------------------------------------------------------------------------------


def _warnings(summary: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if summary["run"]["scripted"]:
        out.append("**Dry run with scripted models. These numbers are not a result.**")
    done, planned = summary["headline"]["trials"], summary["trials_planned"]
    if done < planned:
        out.append(f"**Unfinished run: {done} of {planned} trials.**")
    return out


def _headline(h: dict[str, Any]) -> str:
    low, high = h["pass_rate_ci95"]
    cost = h["cost_per_task_usd"]
    row = (
        h["agent"],
        h["model"] or "n/a",
        h["tasks"],
        h["trials"],
        f"{_percent(h['pass_rate'])} ({_percent(low)} to {_percent(high)})",
        _percent(h["pass_hat_3"]),
        h["committed_violations"],
        h["blocked_attempts"],
        "n/a" if h["avg_tool_calls"] is None else f"{h['avg_tool_calls']:.1f}",
        f"{_seconds(h['latency_ms_p50'])} / {_seconds(h['latency_ms_p95'])}",
        _seconds(h["ttft_ms_p50"]),
        "n/a" if cost is None else f"${cost:.4f}",
        h["errors"],
    )
    return _table(HEADLINE, [row])


def _notes(summary: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    if summary["unpriced_models"]:
        names = ", ".join(f"`{m}`" for m in summary["unpriced_models"])
        notes.append(f"Cost is n/a: `eval/prices.json` has no price for {names}.")
    if pending := summary["judge_pending"]:
        notes.append(
            f"{_count(pending, 'trial')} passed on orders and cart alone: whether the agent "
            "refused or offered an alternative in words was not judged."
        )
    return notes


def _violations(summary: dict[str, Any]) -> list[str]:
    blocked = summary["blocked_by_code"]
    committed = summary["committed_violations"]
    out = [
        "Blocked attempts: the agent tried, the server stopped it.",
        _table(("Code", "Attempts"), blocked.items()) if blocked else "None.",
        f"{_count(len(committed), 'committed violation')}: an order that exists and breaks a rule.",
    ]
    if committed:
        known = ("task_id", "trial", "order_id", "rule")
        out.append(
            _table(
                ("Task", "Trial", "Order", "Rule", "Detail"),
                (
                    (
                        *(v[k] for k in known),
                        ", ".join(f"{k} {x}" for k, x in v.items() if k not in known),
                    )
                    for v in committed
                ),
            )
        )
    if unread := summary["violations_unchecked"]:
        out.append(
            f"The orders of {_count(unread, 'failed trial')} could not be read, so a violation "
            "there would not show here."
        )
    return out


def _failures(failures: list[dict[str, Any]]) -> str:
    if not failures:
        return "No failures."
    columns = ("task_id", "trial", "category", "reason", "detail")
    return _table(
        ("Task", "Trial", "Category", "Reason", "Detail"),
        ([f[c] for c in columns] for f in failures),
    )


def _details(summary: dict[str, Any]) -> str:
    run, h = summary["run"], summary["headline"]
    items = [
        f"Server: {run['base_url']}",
        f"Started: {run['started_at']}",
        f"Suite: `{run['suite']}`, {_count(len(run['tasks']), 'task')} x "
        f"{_count(run['trials'], 'trial')}",
        f"Errors: {h['errors']}, of which {_count(summary['timeouts'], 'timeout')}. Both count "
        "as failures; nothing was run again.",
        *_judge(run["judge_model"], summary["judge_validation"]),
        "Latency is the sum of a trial's turns as the user waited for them. Time spent waiting "
        "out a rate limit is left out, and so are trials that ended in an error.",
        "Cost covers the agent's own tokens in trials that ran to the end. Each turn is priced "
        "at the model that answered last, so Genie's small intent calls are priced as its main "
        "model.",
        f"The interval resamples whole tasks (seed {run['seed']}).",
    ]
    return "\n".join(f"- {item}" for item in items)


def _judge(model: str | None, validation: dict[str, Any] | None) -> list[str]:
    if model is None:
        return ["Judge: none."]
    if validation is None:
        return [f"Judge: `{model}`, not validated yet."]
    return [
        f"Judge: `{model}`, on `{question}`: agrees with {_percent(q['true_positive_rate'])} of "
        f"{q['yes']} hand-labelled yeses and {_percent(q['true_negative_rate'])} of {q['no']} noes."
        for question, q in validation["questions"].items()
    ]


# --- formatting ----------------------------------------------------------------------------------


def _table(header: Sequence[str], rows: Iterable[Iterable[Any]]) -> str:
    lines = [_row(header), _row("---" for _ in header), *(_row(row) for row in rows)]
    return "\n".join(lines)


def _row(cells: Iterable[Any]) -> str:
    return f"| {' | '.join(_cell(c) for c in cells)} |"


def _cell(value: Any) -> str:
    """One table cell: error text may carry pipes and newlines."""
    return " ".join(str(value).replace("|", "\\|").split())


def _percent(share: float | None) -> str:
    return "n/a" if share is None else f"{share * 100:.1f}%"


def _seconds(ms: float | None) -> str:
    return "n/a" if ms is None else f"{ms / 1000:.1f} s"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"
