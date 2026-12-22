"""The safety report's wording tables cover every error code and every registry tool, so a
new code or tool cannot fall through to the generic "a request" / "it was refused"."""

from typing import get_args

from tests.support import Clock
from twiggy.core.audit import record_audit
from twiggy.core.safety import _ACTIONS, _REASONS, blocked_attempts, safety_report
from twiggy.core.types import Ctx, ErrorCode
from twiggy.mcp.tools import TOOLS


def test_every_error_code_has_a_reason():
    assert set(get_args(ErrorCode)) <= set(_REASONS)


def test_every_registry_tool_has_an_action():
    names = {tool.name for tool in TOOLS}
    assert "reorder" in names
    assert names <= set(_ACTIONS)


async def test_a_confirmation_prompt_is_not_counted_as_a_blocked_attempt(veg: Ctx, clock: Clock):
    """Elicitation's place_order ends in `confirmation_pending` (the client then asks the
    user): audited as blocked, but nothing was stopped, so the safety page leaves it out."""
    for code in ("confirmation_pending", "allergen_conflict", "confirmation_pending"):
        await record_audit(
            veg.session,
            veg.user_id,
            tool="place_order" if code == "confirmation_pending" else "add_to_cart",
            outcome="blocked",
            code=code,
            detail={"args": {"dish_id": "D0010"}} if code != "confirmation_pending" else {},
            at=clock.now(),
        )
    report = await safety_report(veg, include_removed_text=False)
    assert [b.code for b in report.blocked] == ["allergen_conflict"]
    assert report.totals.blocked_by_code == {"allergen_conflict": 1}
    assert [b.code for b in await blocked_attempts(veg)] == ["allergen_conflict"]
