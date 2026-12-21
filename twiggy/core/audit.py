"""The audit log: one row per tool call, readable only by the user it belongs to.

Rows are written by the tool runner in their own short transaction, after the call's
transaction has ended, so an audit row never rides on (or rolls back with) the call.
Nothing here commits.
"""

import secrets
import threading
import time
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from twiggy.core.types import Ctx
from twiggy.db.models import AuditEvent

Outcome = Literal["ok", "blocked", "error"]
MAX_LIST_LIMIT = 1000


class AuditEventView(BaseModel):
    id: str
    at: str
    tool: str
    outcome: str
    code: str | None
    detail: dict[str, Any]


_id_lock = threading.Lock()
_last_ns = 0


def _audit_id() -> str:
    """`aud_` + 16 hex digits of a strictly increasing nanosecond stamp + 8 random hex.

    Ids sort in the order they were made within a process, so events recorded in the same
    instant of the call clock (a frozen test clock, or a coarse one) still list in order.
    """
    global _last_ns
    with _id_lock:
        _last_ns = max(time.time_ns(), _last_ns + 1)
        stamp = _last_ns
    return f"aud_{stamp:016x}{secrets.token_hex(4)}"


async def record_audit(
    session: AsyncSession,
    user_id: str | None,
    *,
    tool: str,
    outcome: Outcome,
    code: str | None = None,
    detail: dict[str, Any] | None = None,
    at: datetime,
) -> AuditEventView:
    """Add one audit row to `session` (flushed, not committed)."""
    row = AuditEvent(
        id=_audit_id(),
        user_id=user_id,
        at=at,
        tool=tool,
        outcome=outcome,
        code=code,
        detail=detail or {},
    )
    session.add(row)
    await session.flush()
    return _view(row)


async def list_audit(ctx: Ctx, limit: int = 200) -> list[AuditEventView]:
    """The caller's own most recent `limit` events, oldest first."""
    limit = max(1, min(limit, MAX_LIST_LIMIT))
    rows = await ctx.session.scalars(
        select(AuditEvent)
        .where(AuditEvent.user_id == ctx.user_id)
        .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
        .limit(limit)
    )
    return [_view(row) for row in reversed(list(rows))]


def _view(row: AuditEvent) -> AuditEventView:
    return AuditEventView(
        id=row.id,
        at=row.at.astimezone(UTC).isoformat(),
        tool=row.tool,
        outcome=row.outcome,
        code=row.code,
        detail=dict(row.detail or {}),
    )
