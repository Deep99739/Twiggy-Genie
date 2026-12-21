"""Migration 0008: stored allergens re-read through the current normaliser."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import ROOT
from tests.support import Clock
from twiggy.core.users import create_eval_user
from twiggy.db.models import Profile


def _migration() -> ModuleType:
    path = next(Path(ROOT / "migrations" / "versions").glob("0008_*.py"))
    spec = importlib.util.spec_from_file_location("migration_0008", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = _migration()


def test_revision_chain():
    assert (MIGRATION.revision, MIGRATION.down_revision) == ("0008", "0007")


@pytest.mark.parametrize(
    "allergens,untracked,expected",
    [
        # Saved before "nut" was an alias: it moves to the tracked tags.
        (["peanut"], ["nut", "sesame"], (["peanut", "tree_nut"], ["sesame"])),
        ([], ["cashew nuts", "peanut allergy"], (["peanut", "tree_nut"], [])),
        ([], ["Tree_Nuts", "kiwi"], (["tree_nut"], ["kiwi"])),
        # Already canonical: unchanged.
        (["dairy", "egg"], [], (["dairy", "egg"], [])),
        (["gluten"], ["mustard"], (["gluten"], ["mustard"])),
        # A partly tracked phrase keeps its warning.
        ([], ["sesame and peanut"], (["peanut"], ["sesame and peanut"])),
    ],
)
def test_renormalised(allergens: list[str], untracked: list[str], expected: tuple[list, list]):
    assert MIGRATION.renormalised(allergens, untracked) == expected
    # Idempotent: a second pass changes nothing.
    assert MIGRATION.renormalised(*expected) == expected


async def _user(db: AsyncSession, clock: Clock, allergens: list[str], untracked: list[str]) -> str:
    user_id = (await create_eval_user(db, {"diet": "veg"}, clock.now())).user_id
    await db.execute(
        update(Profile)
        .where(Profile.user_id == user_id)
        .values(allergens=allergens, allergens_untracked=untracked)
    )
    return user_id


async def _run(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as s:
        conn = await s.connection()
        changed = await conn.run_sync(MIGRATION.renormalise)
        await s.commit()
    return changed


async def test_renormalise_rewrites_only_rows_that_change(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
):
    async with sessionmaker() as db:
        old = await _user(db, clock, ["peanut"], ["nut", "sesame"])
        phrase = await _user(db, clock, [], ["pine nuts", "lactose intolerance"])
        fine = await _user(db, clock, ["dairy"], ["kiwi"])
        await db.commit()

    assert await _run(sessionmaker) == 2

    async with sessionmaker() as db:
        rows = {
            uid: await db.get(Profile, uid, populate_existing=True) for uid in (old, phrase, fine)
        }
    assert {uid: (p.allergens, p.allergens_untracked) for uid, p in rows.items() if p} == {
        old: (["peanut", "tree_nut"], ["sesame"]),
        phrase: (["dairy", "tree_nut"], []),
        fine: (["dairy"], ["kiwi"]),
    }

    assert await _run(sessionmaker) == 0  # idempotent
