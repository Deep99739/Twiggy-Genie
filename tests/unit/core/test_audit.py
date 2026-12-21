from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import MakeUser
from twiggy.core.audit import AuditEventView, list_audit, record_audit
from twiggy.core.types import Ctx

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)


async def test_record_and_list(veg: Ctx, db: AsyncSession):
    await record_audit(db, veg.user_id, tool="view_cart", outcome="ok", at=T0)
    await record_audit(
        db,
        veg.user_id,
        tool="place_order",
        outcome="blocked",
        code="confirmation_invalid",
        detail={"tool": "place_order", "code": "confirmation_invalid"},
        at=T0 + timedelta(seconds=5),
    )
    events = await list_audit(veg)
    assert all(isinstance(e, AuditEventView) for e in events)
    assert [(e.tool, e.outcome, e.code) for e in events] == [
        ("view_cart", "ok", None),
        ("place_order", "blocked", "confirmation_invalid"),
    ]
    assert events[0].detail == {}
    assert events[1].detail == {"tool": "place_order", "code": "confirmation_invalid"}
    assert events[0].at == T0.isoformat()
    assert events[0].id.startswith("aud_") and events[0].id != events[1].id


async def test_oldest_first_even_within_one_instant(veg: Ctx, db: AsyncSession):
    """The test clock stands still; insertion order must still be kept."""
    tools = [f"tool_{i:02d}" for i in range(25)]
    for tool in tools:
        await record_audit(db, veg.user_id, tool=tool, outcome="ok", at=T0)
    assert [e.tool for e in await list_audit(veg)] == tools


async def test_time_order_wins_over_insertion_order(veg: Ctx, db: AsyncSession):
    await record_audit(db, veg.user_id, tool="later", outcome="ok", at=T0 + timedelta(1))
    await record_audit(db, veg.user_id, tool="earlier", outcome="ok", at=T0)
    assert [e.tool for e in await list_audit(veg)] == ["earlier", "later"]


async def test_limit_keeps_the_most_recent_events_oldest_first(veg: Ctx, db: AsyncSession):
    for i in range(5):
        await record_audit(db, veg.user_id, tool=f"t{i}", outcome="ok", at=T0 + timedelta(i))
    assert [e.tool for e in await list_audit(veg, limit=3)] == ["t2", "t3", "t4"]
    assert len(await list_audit(veg)) == 5


async def test_only_the_callers_events(veg: Ctx, make_user: MakeUser, db: AsyncSession):
    other = await make_user()
    await record_audit(db, veg.user_id, tool="mine", outcome="ok", at=T0)
    await record_audit(db, other.user_id, tool="theirs", outcome="ok", at=T0)
    await record_audit(db, None, tool="anonymous", outcome="error", at=T0)
    assert [e.tool for e in await list_audit(veg)] == ["mine"]
    assert [e.tool for e in await list_audit(other)] == ["theirs"]
