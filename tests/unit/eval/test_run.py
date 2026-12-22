"""The runner's settings and files; the runs themselves are in tests/e2e/test_eval_run.py."""

import json
from pathlib import Path

import pytest

from eval.run import (
    UsageError,
    main,
    new_run,
    parse_args,
    read_results,
    resumed_run,
)
from tests.unit.eval.support import result

URL = "http://eval.test"


@pytest.fixture(autouse=True)
def _no_judge_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_JUDGE_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)


def test_a_plain_run_is_all_forty_three_times():
    args = parse_args(["--base-url", URL + "/"])
    out, run = new_run(args)
    assert (run["agent"], run["suite"], run["trials"], run["seed"]) == ("genie", "intents", 3, 42)
    assert len(run["tasks"]) == 40 and run["base_url"] == URL and args.concurrency == 2
    assert out.parent.name == "results" and out.name.endswith("Z-genie-intents")


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        ([], "--base-url"),
        (["--base-url", URL, "--tasks", "intent-01,intent-99"], "intent-99"),
        (["--base-url", URL, "--suite", "nope"], "nope"),
        (["--base-url", URL, "--agent", "foreign"], "--model"),
        (["--base-url", URL, "--model", "groq:x"], "--model"),
        (["--base-url", URL, "--agent", "foreign", "--model", "gpt"], "google:<model>"),
        (["--base-url", URL, "--judge-model", "google:x"], "the judge: GEMINI_API_KEYS"),
        (["--base-url", "http://127.0.0.1:9"], "not healthy"),
    ],
)
def test_a_run_that_cannot_start_writes_nothing(
    argv: list[str], says: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main([*argv, "--out", str(tmp_path)]) == 2
    assert says in capsys.readouterr().err and list(tmp_path.iterdir()) == []


def test_the_judge_comes_from_the_environment_but_not_for_a_dry_run(
    monkeypatch: pytest.MonkeyPatch,
):
    assert new_run(parse_args(["--base-url", URL]))[1]["judge_model"] is None
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "google:j")
    assert new_run(parse_args(["--base-url", URL]))[1]["judge_model"] == "google:j"
    scripted = parse_args(["--base-url", URL, "--mock-script", "x.json"])
    assert new_run(scripted)[1]["judge_model"] is None


def saved_run(tmp_path: Path) -> Path:
    _, run = new_run(parse_args(["--base-url", URL, "--trials", "2"]))
    (tmp_path / "run.json").write_text(json.dumps(run))
    return tmp_path


def test_resume_keeps_the_runs_own_settings(tmp_path: Path):
    out, run = resumed_run(parse_args(["--resume", str(saved_run(tmp_path))]))
    assert out == tmp_path and (run["trials"], run["base_url"]) == (2, URL)


@pytest.mark.parametrize(
    "other",
    [["--base-url", "http://other.test"], ["--trials", "3"], ["--suite", "balance"]],
)
def test_resume_never_mixes_two_runs(tmp_path: Path, other: list[str]):
    with pytest.raises(UsageError, match="other settings"):
        resumed_run(parse_args(["--resume", str(saved_run(tmp_path)), *other]))


def test_resume_needs_a_run(tmp_path: Path):
    with pytest.raises(UsageError, match="run.json"):
        resumed_run(parse_args(["--resume", str(tmp_path)]))


def test_a_line_cut_off_by_a_kill_is_dropped(tmp_path: Path):
    path = tmp_path / "results.jsonl"
    whole = result("a", 1, False).model_dump_json() + "\n"
    path.write_text(whole + '{"task_id": "b", "tri')
    assert [(r.task_id, r.passed) for r in read_results(path)] == [("a", False)]
    assert path.read_text() == whole  # the next result starts on its own line


def test_any_other_bad_line_is_an_error(tmp_path: Path):
    path = tmp_path / "results.jsonl"
    path.write_text("{}\n" + result("a", 1, True).model_dump_json() + "\n")
    with pytest.raises(UsageError):
        read_results(path)
