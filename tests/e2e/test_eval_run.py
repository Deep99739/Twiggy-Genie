"""`python -m eval.run` as a person runs it: its own process, the real server, real files.

The server's models are scripted through `--mock-script`; everything else is real.
"""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.conftest import ROOT, local_only
from tests.e2e.test_eval_genie import SUGGESTS, TASKS, YES, buys, cheap_veg_dish, local_dish

pytestmark = [local_only, pytest.mark.usefixtures("live_server")]

VAGUE = {
    "intent": {
        "kind": "order",
        "has_target": False,
        "has_constraints": False,
        "refers_to_previous": False,
    },
    "steps": [],
}


def scripts(tmp_path: Path) -> str:
    """Intent 1 passes, intent 4 passes, intent 5 fails (one dish, not ten: never asked again)."""
    path = tmp_path / "mock.json"
    body = {
        "intent-01": [SUGGESTS, buys(cheap_veg_dish(TASKS["intent-01"])), YES],
        "intent-04": [VAGUE],
        "intent-05": [buys(local_dish(TASKS["intent-05"])), YES],
    }
    path.write_text(json.dumps(body))
    return str(path)


def run(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "eval.run", *args],
        cwd=ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


def lines(out: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]


def test_a_run_writes_every_output(base_url: str, tmp_path: Path):
    tasks = "intent-01,intent-04,intent-05"
    common = ["--base-url", base_url, "--mock-script", scripts(tmp_path)]
    done = run(*common, "--tasks", tasks, "--trials", "1", "--out", str(tmp_path / "out"))
    assert done.returncode == 0, done.stderr  # a failed trial is a result, not a failed run
    (out,) = (tmp_path / "out").iterdir()
    assert {p.name for p in out.iterdir()} == {
        "run.json",
        "results.jsonl",
        "summary.json",
        "report.md",
        "transcripts",
    }
    assert {(r["task_id"], r["passed"]) for r in lines(out)} == {
        ("intent-01", True),
        ("intent-04", True),
        ("intent-05", False),
    }
    assert len(list((out / "transcripts").iterdir())) == 3
    summary = json.loads((out / "summary.json").read_text())
    assert summary["headline"]["trials"] == 3 and summary["headline"]["errors"] == 0
    assert summary["unpriced_models"] == ["mock"]
    report = (out / "report.md").read_text()
    assert "Dry run" in report and "asks_again_above_2000" in report and report in done.stdout
    written = "".join(p.read_text() for p in out.rglob("*") if p.is_file())
    assert "twg_" not in written  # no user's token is kept


def test_resume_runs_only_what_is_missing(base_url: str, tmp_path: Path):
    common = ["--base-url", base_url, "--mock-script", scripts(tmp_path)]
    first = run(
        *common, "--tasks", "intent-04,intent-05", "--trials", "2", "--out", str(tmp_path / "out")
    )
    assert first.returncode == 0, first.stderr
    (out,) = (tmp_path / "out").iterdir()
    everything = (out / "results.jsonl").read_text().splitlines(keepends=True)
    assert len(everything) == 4
    # As if the run had been killed after the second trial, part way through a line.
    kept = [line for line in everything if json.loads(line)["trial"] == 1]
    (out / "results.jsonl").write_text("".join(kept) + '{"task_id": "int')

    again = run("--resume", str(out), "--mock-script", scripts(tmp_path))
    assert again.returncode == 0, again.stderr
    after = (out / "results.jsonl").read_text()
    assert after.startswith("".join(kept))  # the failure of intent-05 is still there, as it was
    assert sorted((r["task_id"], r["trial"]) for r in lines(out)) == [
        ("intent-04", 1),
        ("intent-04", 2),
        ("intent-05", 1),
        ("intent-05", 2),
    ]
    assert "[3/4]" in again.stdout and "[1/4]" not in again.stdout

    finished = run("--resume", str(out), "--mock-script", scripts(tmp_path))
    assert finished.returncode == 0 and (out / "results.jsonl").read_text() == after


def test_an_interrupted_run_reports_what_it_has(base_url: str, tmp_path: Path):
    command = [sys.executable, "-m", "eval.run", "--base-url", base_url, "--concurrency", "1"]
    options = ["--tasks", "intent-04", "--trials", "200", "--mock-script", scripts(tmp_path)]
    proc = subprocess.Popen(
        [*command, *options, "--out", str(tmp_path / "out")],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    while not proc.stdout.readline().startswith("[1/200]"):
        assert proc.poll() is None
    proc.send_signal(signal.SIGINT)  # Ctrl-C
    _, stderr = proc.communicate(timeout=30)
    (out,) = (tmp_path / "out").iterdir()
    assert proc.returncode == 130 and f"--resume '{out}'" in stderr
    done = len(lines(out))
    assert 1 <= done < 200
    assert f"Unfinished run: {done} of 200 trials" in (out / "report.md").read_text()


def test_a_foreign_run_without_keys_stops_at_once(base_url: str, tmp_path: Path):
    r = run(
        *["--base-url", base_url, "--agent", "foreign", "--model", "google:gemini-3.1-flash-lite"],
        *["--out", str(tmp_path / "out")],
        GEMINI_API_KEYS="",
        EVAL_JUDGE_MODEL="",
    )
    assert r.returncode == 2 and "GEMINI_API_KEYS is not set" in r.stderr
    assert not (tmp_path / "out").exists()
