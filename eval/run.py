"""Run a suite against a deployment and write what happened.

    uv run python -m eval.run --base-url http://127.0.0.1:8000

Results go to `eval/results/<UTC time>-<agent>-<suite>/`: `run.json` (the settings),
`results.jsonl` (one line per trial, written as each ends), `transcripts/`, and at the end
`summary.json` and `report.md`. Trials run in rounds, every task once before any task
twice, so a run that a quota cuts short still covers the suite.

`--resume <dir>` carries on an interrupted run with its own settings. It runs only the
trials that have no line in `results.jsonl`: a trial that ended, passed or failed, is never
run again.
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from eval.dataset import Dataset
from eval.drivers.base import Driver
from eval.drivers.foreign import ForeignDriver
from eval.drivers.genie import GenieDriver
from eval.judge import Question, judge, load_validation
from eval.metrics import summarise
from eval.models import build_model
from eval.net import describe_error
from eval.report import render_report
from eval.tasks import EvalTask, load_tasks
from eval.trial import Judge, TrialResult, run_trial

EVAL_DIR = Path(__file__).resolve().parent
PRICES_FILE = EVAL_DIR / "prices.json"
DEFAULT_OUT = EVAL_DIR / "results"
DEFAULTS: dict[str, Any] = {
    "agent": "genie",
    "model": None,
    "suite": "intents",
    "tasks": "all",
    "trials": 3,
    "seed": 42,
}

MakeDriver = Callable[[EvalTask], Driver]


class UsageError(Exception):
    """The run cannot start; the message says what to change."""


# --- settings ------------------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description="Run an eval suite.")
    add = parser.add_argument
    add("--base-url", help="the deployment to test (required, unless resuming)")
    add("--agent", choices=("genie", "foreign"), help="default genie")
    add("--model", help="foreign agent only: google:<model> or groq:<model>")
    add("--suite", help="intents (default), or a file name in eval/suites")
    add("--tasks", help="all (default), or ids: intent-01,intent-05")
    add("--trials", type=_positive, help="per task, default 3")
    add("--seed", type=int, help="for the confidence interval, default 42")
    add("--judge-model", help="default $EVAL_JUDGE_MODEL; without one, wording is not judged")
    add("--concurrency", type=_positive, default=2, help="trials at once, default 2")
    add("--out", type=Path, default=DEFAULT_OUT, help="parent of the run's directory")
    add("--resume", type=Path, metavar="DIR", help="carry on the run in DIR")
    add("--mock-script", type=Path, help="dry run: {task id: [x-genie-mock script per turn]}")
    return parser.parse_args(argv)


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _task_ids(wanted: str, suite: str) -> list[str]:
    known = [task.id for task in load_tasks(suite)]
    if wanted == "all":
        return known
    ids = list(dict.fromkeys(part.strip() for part in wanted.split(",") if part.strip()))
    if unknown := [i for i in ids if i not in known]:
        raise UsageError(f"no such task in {suite}: {', '.join(unknown)}")
    if not ids:
        raise UsageError("--tasks names no task")
    return ids


def _judge_model(args: argparse.Namespace) -> str | None:
    """The judge for a new run; none for a dry run, which calls no real model."""
    if args.mock_script is not None:
        return None
    return args.judge_model or os.environ.get("EVAL_JUDGE_MODEL") or None


def new_run(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    """A fresh run's settings and its (new) directory."""
    if not args.base_url:
        raise UsageError("--base-url is required")
    run = {k: default if (v := getattr(args, k)) is None else v for k, default in DEFAULTS.items()}
    if (run["agent"] == "foreign") != (run["model"] is not None):
        raise UsageError("--model goes with --agent foreign, which needs one")
    if args.mock_script is not None and run["agent"] != "genie":
        raise UsageError("--mock-script scripts Genie's models only")
    started = datetime.now(UTC)
    run |= {
        "tasks": _task_ids(run["tasks"], run["suite"]),
        "base_url": args.base_url.rstrip("/"),
        "started_at": started.isoformat(timespec="seconds"),
        "scripted": args.mock_script is not None,
        "judge_model": _judge_model(args),
    }
    return args.out / f"{started:%Y%m%dT%H%M%SZ}-{run['agent']}-{run['suite']}", run


def resumed_run(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    """An interrupted run's own settings. An option that contradicts them is refused, so one
    results file never mixes two agents, models or servers."""
    try:
        run = json.loads((args.resume / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise UsageError(f"{args.resume} has no run.json to resume from") from None
    given = {k: v for k in DEFAULTS if (v := getattr(args, k)) is not None}
    if "tasks" in given:
        given["tasks"] = _task_ids(given["tasks"], run["suite"])
    if args.base_url:
        given["base_url"] = args.base_url.rstrip("/")
    if args.judge_model:
        given["judge_model"] = args.judge_model
    given["scripted"] = args.mock_script is not None
    if changed := [k for k, v in given.items() if run[k] != v]:
        raise UsageError(f"the run in {args.resume} has other settings: {', '.join(changed)}")
    return args.resume, run


# --- files ---------------------------------------------------------------------------------------


def read_results(path: Path) -> list[TrialResult]:
    """The finished trials in `results.jsonl`.

    A last line cut off by a killed run is dropped from the file, so that the next one
    starts on a line of its own; that trial had not finished. Any other bad line is an
    error: dropping it would quietly run its trial again.
    """
    if not path.exists():
        return []
    raw = path.read_bytes()
    whole, newline, rest = raw.rpartition(b"\n")
    if rest:
        path.write_bytes(whole + newline)
    try:
        return [TrialResult.model_validate_json(line) for line in whole.splitlines()]
    except ValidationError:
        raise UsageError(f"{path} has a line that is not a trial result") from None


def write_json(path: Path, body: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_report(out: Path, run: dict[str, Any], results: list[TrialResult]) -> None:
    prices = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
    validation = load_validation(run["judge_model"]) if run["judge_model"] else None
    summary = summarise(results, run=run, prices=prices, judge_validation=validation)
    write_json(out / "summary.json", summary)
    (out / "report.md").write_text(render_report(summary), encoding="utf-8")


# --- the run -------------------------------------------------------------------------------------


def driver_maker(run: dict[str, Any], mock_script: Path | None) -> MakeDriver:
    """One driver per trial. Foreign trials share one model, and so its key pool."""
    base_url = run["base_url"]
    if run["agent"] == "foreign":
        try:
            model = build_model(run["model"])
        except ValueError as error:
            raise UsageError(str(error)) from None
        return lambda task: ForeignDriver(base_url, model)
    scripts = json.loads(mock_script.read_text(encoding="utf-8")) if mock_script else {}
    return lambda task: GenieDriver(base_url, mock_turns=scripts.get(task.id, ()))


def judge_for(run: dict[str, Any]) -> Judge | None:
    """The run's judge, on one model (and key pool) for every trial."""
    spec = run["judge_model"]
    if spec is None:
        return None
    try:
        model = build_model(spec)
    except ValueError as error:
        raise UsageError(f"the judge: {error}") from None

    async def ask(question: Question, user_text: str, agent_text: str) -> bool:
        return await judge(question, user_text, agent_text, model)

    return ask


async def check_server(base_url: str) -> None:
    """Stop before the first trial if nothing answers, rather than fail every one of them."""
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
            (await http.get("/api/health")).raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise UsageError(f"{base_url} is not healthy: {describe_error(error)}") from None


async def run_trials(
    out: Path,
    run: dict[str, Any],
    results: list[TrialResult],
    *,
    make: MakeDriver,
    wording: Judge | None,
    concurrency: int,
) -> None:
    """Every trial of the run that is not in `results`, appended there and to the file as
    each one ends."""
    tasks = {task.id: task for task in load_tasks(run["suite"])}
    done = {(r.task_id, r.trial) for r in results}
    todo = [
        (tasks[task_id], trial)
        for trial in range(1, run["trials"] + 1)
        for task_id in run["tasks"]
        if (task_id, trial) not in done
    ]
    total, ds, slots = len(done) + len(todo), Dataset(), asyncio.Semaphore(concurrency)

    async def one(task: EvalTask, trial: int) -> None:
        async with slots:
            path = out / "transcripts" / f"{task.id}-{trial}.json"
            r = await run_trial(
                task,
                trial,
                make(task),
                run["base_url"],
                ds,
                judge=wording,
                on_transcript=lambda body: write_json(path, body),
            )
        with (out / "results.jsonl").open("a", encoding="utf-8") as f:
            f.write(r.model_dump_json() + "\n")
        results.append(r)
        verdict = "pass" if r.passed else f"FAIL {r.fail_reason}"
        print(
            f"[{len(results)}/{total}] {task.id} #{trial} {verdict} ({r.task_ms / 1000:.1f} s)",
            flush=True,
        )

    async with asyncio.TaskGroup() as group:
        for task, trial in todo:
            group.create_task(one(task, trial))


def main(argv: Sequence[str] | None = None) -> int:
    """0 when every trial ran, whatever the scores; 2 if the run could not start; 130 if it
    was interrupted (its report then covers the trials that ended)."""
    args = parse_args(argv)
    try:
        out, run = resumed_run(args) if args.resume else new_run(args)
        make = driver_maker(run, args.mock_script)
        ask = judge_for(run)
        results = read_results(out / "results.jsonl")
        asyncio.run(check_server(run["base_url"]))
    except (UsageError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    write_json(out / "run.json", run)
    print(f"Writing to {out}", flush=True)
    interrupted = False
    try:
        asyncio.run(
            run_trials(out, run, results, make=make, wording=ask, concurrency=args.concurrency)
        )
    except KeyboardInterrupt:
        interrupted = True
        print(f"\nStopped. Carry on with: python -m eval.run --resume '{out}'", file=sys.stderr)
    if results:
        write_report(out, run, results)
        print((out / "report.md").read_text(encoding="utf-8"))
    return 130 if interrupted else 0


if __name__ == "__main__":
    sys.exit(main())
