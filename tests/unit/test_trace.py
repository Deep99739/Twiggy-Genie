"""`python -m twiggy.trace`: a trace in plain text, and a draft eval task without the user's
personal details."""

import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eval.tasks import _check_expect  # pyright: ignore[reportPrivateUsage]
from tests.conftest import ROOT
from tests.support import Clock
from twiggy.config import get_settings
from twiggy.core.users import create_eval_user
from twiggy.db.models import Address, ChatTurn, User
from twiggy.trace import without_personal_details

REFERENCE = "tw_AbCdEf-_12"
TRACE = {
    "ms": 4210,
    "failure": "ModelHTTPError 503",
    "model_calls": [
        {
            "model": "small",
            "ms": 310,
            "input_tokens": 1200,
            "output_tokens": 40,
            "cached_input_tokens": 1000,
            "failure": None,
        },
        {
            "model": "big",
            "ms": 900,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "failure": "ModelHTTPError 503",
        },
    ],
    "tool_calls": [{"name": "add_to_cart", "ms": 35, "code": "allergen_conflict"}],
}


@pytest.fixture
async def failed_turn(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> None:
    profile = {"diet": "veg", "allergens": ["peanut", "kiwi"], "city": "Pune", "budget": 400}
    async with sessionmaker() as s:
        user = await create_eval_user(s, profile, clock.now())
        await s.execute(
            update(User)
            .where(User.id == user.user_id)
            .values(name="Meera Rao", email="meera@example.in")
        )
        await s.execute(
            update(Address)
            .where(Address.user_id == user.user_id)
            .values(line="Flat 4, Lotus Lane, Pune")
        )
        s.add(
            ChatTurn(
                id="turn_1",
                user_id=user.user_id,
                chat_id="chat_1",
                user_text="Meera here, two idlis to 4 Lotus Lane, bill meera@example.in",
                parts=[],
                model_messages=[],
                status="failed",
                trace_id=REFERENCE,
                trace=TRACE,
            )
        )
        await s.commit()


def trace_command(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": get_settings().TEST_DATABASE_URL}
    return subprocess.run(
        [sys.executable, "-m", "twiggy.trace", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


async def test_a_trace_is_printed_in_plain_text(failed_turn: None):
    done = trace_command(REFERENCE)
    assert done.returncode == 0, done.stderr
    for words in (
        f"{REFERENCE}  failed",
        "took      4,210 ms",
        "failure   ModelHTTPError 503",
        "310 ms  small: 1,200 tokens in (1,000 cached), 40 out",
        "900 ms  big: failed, ModelHTTPError 503",
        "35 ms  add_to_cart: allergen_conflict",
    ):
        assert words in done.stdout
    assert "idlis" not in done.stdout and "Meera" not in done.stdout


async def test_the_draft_task_has_the_profile_and_no_personal_details(failed_turn: None):
    done = trace_command(REFERENCE, "--eval")
    assert done.returncode == 0, done.stderr
    task = json.loads(done.stdout)
    assert task["profile"] == {
        "diet": "veg",
        "allergens": ["peanut", "kiwi"],
        "city": "Pune",
        "budget": 400,
    }
    assert "two idlis" in task["text"]
    for private in ("Meera", "meera", "example.in", "Lotus"):
        assert private not in done.stdout + done.stderr
    # Nothing runs it by accident: the harness wants an expectation first.
    with pytest.raises(ValueError, match="nothing to check"):
        _check_expect("draft", task["expect"])


async def test_an_unknown_reference_says_so(sessionmaker: async_sessionmaker[AsyncSession]):
    done = trace_command("tw_nothing")
    assert done.returncode == 1 and "No reply has the reference" in done.stderr


def test_ordinary_words_are_left_alone():
    text = without_personal_details(
        "Order rao's idli in Pune for Al", name="Al Rao", addresses=["Pune, MG"]
    )
    assert text == "Order [removed]'s idli in [removed] for Al"
