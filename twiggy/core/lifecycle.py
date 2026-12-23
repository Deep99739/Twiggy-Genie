"""The simulated order lifecycle: when each status is reached, and what an order is now.

An order's schedule is fixed when it is placed, as ISO times in UTC. Its status is
computed from the clock on every read; no background worker moves it along. Times are
in simulated minutes after placing, each `seconds_per_minute` real seconds long:
ACCEPTED at 1, PREPARING at 2, OUT_FOR_DELIVERY at max(prep, 3) and DELIVERED at
prep + travel, kept at least a minute after pickup so the statuses stay in order.
"""

import math
from datetime import UTC, datetime, timedelta

from twiggy.core.types import OrderStatus, TimelineEntry

STATUSES: tuple[OrderStatus, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
ACCEPTED_MINUTE = 1
PREPARING_MINUTE = 2
EARLIEST_PICKUP_MINUTE = 3


def _minutes(prep_min: int, travel_min: int) -> dict[OrderStatus, int]:
    pickup = max(prep_min, EARLIEST_PICKUP_MINUTE)
    return {
        "PLACED": 0,
        "ACCEPTED": ACCEPTED_MINUTE,
        "PREPARING": PREPARING_MINUTE,
        "OUT_FOR_DELIVERY": pickup,
        "DELIVERED": max(prep_min + travel_min, pickup + 1),
    }


def build_schedule(
    placed_at: datetime, prep_min: int, travel_min: int, seconds_per_minute: float
) -> dict[str, str]:
    """ISO times (UTC, `+00:00`) at which the order reaches each of the five statuses."""
    if placed_at.tzinfo is None or placed_at.utcoffset() is None:
        raise ValueError("placed_at must be timezone-aware")
    if not (math.isfinite(seconds_per_minute) and seconds_per_minute > 0):
        raise ValueError("seconds_per_minute must be a positive number")
    start = placed_at.astimezone(UTC)
    return {
        status: (start + timedelta(seconds=minute * seconds_per_minute)).isoformat()
        for status, minute in _minutes(prep_min, travel_min).items()
    }


def status_at(
    schedule: dict[str, str], cancelled_at: datetime | None, now: datetime
) -> OrderStatus:
    """CANCELLED once cancelled; otherwise the latest status whose time has come."""
    if cancelled_at is not None:
        return "CANCELLED"
    current: OrderStatus = "PLACED"
    for status in STATUSES:
        if datetime.fromisoformat(schedule[status]) <= now:
            current = status
    return current


def next_change_at(
    schedule: dict[str, str], cancelled_at: datetime | None, now: datetime
) -> datetime | None:
    """When the status next changes by the clock alone; None once delivered or cancelled."""
    if cancelled_at is not None:
        return None
    times = (datetime.fromisoformat(schedule[status]) for status in STATUSES)
    return min((at for at in times if at > now), default=None)


def timeline(
    schedule: dict[str, str], cancelled_at: datetime | None, now: datetime
) -> list[TimelineEntry]:
    """The five statuses with their times; `reached` stops at a cancellation."""
    entries = []
    for status in STATUSES:
        at = datetime.fromisoformat(schedule[status])
        reached = at <= now and (cancelled_at is None or at <= cancelled_at)
        entries.append(TimelineEntry(status=status, at=schedule[status], reached=reached))
    return entries
