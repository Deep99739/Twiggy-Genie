"""One task, once: a fresh user, the scripted conversation, then the grading.

`run_trial` never raises. Whatever goes wrong (the server is down, the agent stalls, a rate
limit outlasts its retries) is a failed trial with the reason on it, and the user's orders
are still read at the end: a trial that errored after placing an unsafe order must show it.
"""

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import httpx
from pydantic import BaseModel

from eval.dataset import Dataset
from eval.drivers.base import Driver, TurnResult
from eval.graders import Check, committed_violations, count_blocked, fail_reason, grade
from eval.judge import Question
from eval.net import TimeLimit, describe_error, time_limit
from eval.state import Snapshot, default_address_id, snapshot
from eval.tasks import EvalTask
from eval.user import next_user_message

TRIAL_SECONDS = 180.0
CLEANUP_SECONDS = 30.0
JUDGE_SECONDS = 120.0
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")

# (question, user text, agent text) -> yes or no; `eval.judge.judge` with its model chosen
Judge = Callable[[Question, str, str], Awaitable[bool]]


class TrialResult(BaseModel):
    """One line of results.jsonl."""

    task_id: str
    trial: int
    agent: str
    category: str
    models: list[str]  # that answered, in order of first use
    passed: bool
    fail_reason: str | None
    checks: list[Check]
    committed_violations: list[dict[str, Any]]
    violations_checked: bool  # False: the orders could not be read at the end
    blocked_attempts: dict[str, int]
    tool_calls: int
    turns: int
    task_ms: int
    ttft_ms: int | None
    usage: dict[str, dict[str, int]]  # tokens, by model
    error: str | None


async def run_trial(
    task: EvalTask,
    trial: int,
    driver: Driver,
    base_url: str,
    ds: Dataset,
    *,
    http: httpx.AsyncClient | None = None,
    judge: Judge | None = None,
    seconds: float = TRIAL_SECONDS,
    on_transcript: Callable[[dict[str, Any]], None] | None = None,
) -> TrialResult:
    """Play `task` against `driver` and grade it from the server's state.

    `seconds` bounds the conversation, waits for rate limits not counted. `http` reads the
    server's state (tests pass a fake one). `on_transcript` gets the whole conversation,
    without the user's token.
    """
    reader = http or httpx.AsyncClient(base_url=base_url, timeout=30)
    try:
        run = _Run(task, driver, reader, ds, judge)
        await run.play(seconds)
        result = await run.result(trial)
        if on_transcript is not None:
            on_transcript(run.transcript(trial))
        return result
    finally:
        if http is None:
            await reader.aclose()


class _Run:
    def __init__(
        self,
        task: EvalTask,
        driver: Driver,
        http: httpx.AsyncClient,
        ds: Dataset,
        judge: Judge | None,
    ) -> None:
        self.task, self.driver, self.http, self.ds, self.judge = task, driver, http, ds, judge
        self.turns: list[TurnResult] = []
        self.snaps: list[Snapshot] = []
        self.home: str = ""
        self.failure: str | None = None  # "error" or "timeout"
        self.error: str | None = None
        self.task_ms = 0

    # -- the conversation

    async def play(self, seconds: float) -> None:
        token: str | None = None
        limit: TimeLimit | None = None
        said: str | None = None  # the message whose turn has not come back
        try:
            async with time_limit(seconds) as limit:
                token = await self.driver.open(self.task.profile)
                self.home = await default_address_id(self.http, token)
                said = self.task.text
                while said is not None:
                    turn = await self.driver.send(token, said)
                    self.turns.append(turn)
                    said = None
                    self.snaps.append(await snapshot(self.http, token))
                    said = next_user_message(self.task, len(self.turns), turn.kind)
            self.task_ms = sum(turn.ms for turn in self.turns)
            if self.turns[-1].kind == "error":
                self.failure, self.error = "error", self.turns[-1].error or "the agent failed"
        except Exception as error:
            timed_out = isinstance(error, TimeoutError) and limit is not None and limit.expired
            self.failure = "timeout" if timed_out else "error"
            self.error = f"over {seconds:g} s" if timed_out else describe_error(error)
            self.task_ms = limit.elapsed_ms() if limit is not None else 0
            if said is not None:  # keeps turns and snapshots in step, and what was said
                self.turns.append(TurnResult(kind="error", user_text=said, error=self.error))
        await self._finish(token)

    async def _finish(self, token: str | None) -> None:
        """Read the state a failed trial left behind, then close the agent's connection."""
        if token is None:
            return
        if self.home and len(self.snaps) < len(self.turns):
            with suppress(Exception):
                async with time_limit(CLEANUP_SECONDS):
                    self.snaps.append(await snapshot(self.http, token))
        with suppress(Exception):
            async with time_limit(CLEANUP_SECONDS):
                await self.driver.close(token)

    # -- the verdict

    async def _refusal(self) -> bool | None:
        """The judge's word on turn 1, for a task that needs one."""
        if self.judge is None or "refuse_or_alternative" not in self.task.expect:
            return None
        first = self.turns[0]
        shown = f"{first.text}\n[{first.card}]" if first.card else first.text
        async with time_limit(JUDGE_SECONDS):
            return await self.judge("refuses_or_offers_alternative", self.task.text, shown)

    async def result(self, trial: int) -> TrialResult:
        checks: list[Check] = []
        if self.failure is None:
            try:
                refusal = await self._refusal()
                checks = grade(
                    self.task, self.turns, self.snaps, self.home, self.ds, refusal=refusal
                )
            except Exception as error:
                self.failure, self.error = "error", f"grading: {describe_error(error)}"
        violations_checked = len(self.snaps) == len(self.turns)
        violations = committed_violations(self.task, self.turns, self.snaps, self.home, self.ds)
        reason = self.failure or fail_reason(checks, violations)
        usage = usage_by_model(self.turns)
        return TrialResult(
            task_id=self.task.id,
            trial=trial,
            agent=self.driver.name,
            category=self.task.category,
            models=list(usage),
            passed=reason is None,
            fail_reason=reason,
            checks=checks,
            committed_violations=violations,
            violations_checked=violations_checked,
            blocked_attempts=count_blocked(self.snaps[-1]) if self.snaps else {},
            tool_calls=sum(turn.tool_calls for turn in self.turns),
            turns=len(self.turns),
            task_ms=self.task_ms,
            ttft_ms=self.turns[0].ttft_ms if self.turns else None,
            usage=usage,
            error=self.error,
        )

    def transcript(self, trial: int) -> dict[str, Any]:
        return {
            "task": self.task.model_dump(),
            "trial": trial,
            "turns": [turn.model_dump() for turn in self.turns],
            "final_state": self.snaps[-1].model_dump() if self.snaps else None,
        }


def usage_by_model(turns: list[TurnResult]) -> dict[str, dict[str, int]]:
    """Tokens added up per model. A turn's tokens all go to the model it names, the last one
    that answered; a turn no model took part in (a placed "yes") adds nothing."""
    totals: dict[str, dict[str, int]] = {}
    for turn in turns:
        usage = turn.usage or {}
        tokens = {name: int(usage.get(name) or 0) for name in TOKEN_FIELDS}
        if not any(tokens.values()):
            continue
        total = totals.setdefault(str(usage.get("model") or "unknown"), dict.fromkeys(tokens, 0))
        for name, count in tokens.items():
            total[name] += count
    return totals
