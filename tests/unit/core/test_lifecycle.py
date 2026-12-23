from datetime import UTC, datetime, timedelta, timezone

import pytest

from twiggy.core.lifecycle import STATUSES, build_schedule, next_change_at, status_at, timeline

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)


def test_schedule_and_status():
    t0 = T0
    s = build_schedule(t0, 10, 22, 3)
    assert s["PLACED"] == "2026-12-21T10:00:00+00:00"
    assert s["ACCEPTED"] == "2026-12-21T10:00:03+00:00"  # minute 1
    assert s["PREPARING"] == "2026-12-21T10:00:06+00:00"  # minute 2
    assert s["OUT_FOR_DELIVERY"] == "2026-12-21T10:00:30+00:00"  # max(prep, 3) = 10
    assert s["DELIVERED"] == "2026-12-21T10:01:36+00:00"  # 32

    def at(sec: int) -> str:
        return status_at(s, None, t0 + timedelta(seconds=sec))

    assert [at(2), at(3), at(29), at(95), at(3600)] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    assert status_at(s, t0, t0 + timedelta(hours=1)) == "CANCELLED"


def test_schedule_has_the_five_statuses_in_order():
    s = build_schedule(T0, 10, 22, 3)
    assert list(s) == list(STATUSES)
    assert STATUSES == ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
    times = [datetime.fromisoformat(v) for v in s.values()]
    assert times == sorted(times) and len(set(times)) == 5


def test_status_changes_exactly_at_each_boundary():
    s = build_schedule(T0, 10, 22, 3)
    for status, iso in s.items():
        moment = datetime.fromisoformat(iso)
        assert status_at(s, None, moment) == status
        if status != "PLACED":
            assert status_at(s, None, moment - timedelta(microseconds=1)) != status


def test_quick_dish_still_goes_out_at_minute_three():
    # prep 1, travel 2: out for delivery at max(1, 3) = 3; delivered at max(3, 3 + 1) = 4.
    s = build_schedule(T0, 1, 2, 60)
    assert s["OUT_FOR_DELIVERY"] == "2026-12-21T10:03:00+00:00"
    assert s["DELIVERED"] == "2026-12-21T10:04:00+00:00"
    # prep 2, travel 5: delivered at prep + travel = 7.
    s = build_schedule(T0, 2, 5, 60)
    assert s["OUT_FOR_DELIVERY"] == "2026-12-21T10:03:00+00:00"
    assert s["DELIVERED"] == "2026-12-21T10:07:00+00:00"


def test_fractional_seconds_per_minute():
    s = build_schedule(T0, 10, 22, 0.5)
    assert s["ACCEPTED"] == "2026-12-21T10:00:00.500000+00:00"
    assert s["DELIVERED"] == "2026-12-21T10:00:16+00:00"


def test_times_are_written_in_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    s = build_schedule(datetime(2026, 12, 21, 15, 30, tzinfo=ist), 10, 22, 3)
    assert s["PLACED"] == "2026-12-21T10:00:00+00:00"
    assert all(v.endswith("+00:00") for v in s.values())


def test_naive_or_bad_inputs_are_refused():
    with pytest.raises(ValueError, match="timezone"):
        build_schedule(datetime(2026, 12, 21, 10, 0), 10, 22, 3)
    for bad in (0, -1, float("nan")):
        with pytest.raises(ValueError, match="seconds_per_minute"):
            build_schedule(T0, 10, 22, bad)


def test_before_placing_reads_as_placed():
    s = build_schedule(T0, 10, 22, 3)
    assert status_at(s, None, T0 - timedelta(minutes=5)) == "PLACED"


def test_cancelled_wins_whatever_the_clock():
    s = build_schedule(T0, 10, 22, 3)
    cancelled = T0 + timedelta(seconds=4)
    for sec in (4, 30, 3600):
        assert status_at(s, cancelled, T0 + timedelta(seconds=sec)) == "CANCELLED"


def test_timeline_follows_the_clock():
    s = build_schedule(T0, 10, 22, 3)
    entries = timeline(s, None, T0 + timedelta(seconds=6))
    assert [e.status for e in entries] == list(STATUSES)
    assert [e.at for e in entries] == list(s.values())
    assert [e.reached for e in entries] == [True, True, True, False, False]
    assert all(e.reached for e in timeline(s, None, T0 + timedelta(hours=1)))


def test_timeline_stops_at_cancellation():
    s = build_schedule(T0, 10, 22, 3)
    cancelled = T0 + timedelta(seconds=4)  # after ACCEPTED (3 s), before PREPARING (6 s)
    entries = timeline(s, cancelled, T0 + timedelta(hours=1))
    assert [e.reached for e in entries] == [True, True, False, False, False]
    # Cancelled exactly as a status was reached: that status counts as reached.
    entries = timeline(s, T0 + timedelta(seconds=3), T0 + timedelta(hours=1))
    assert [e.reached for e in entries] == [True, True, False, False, False]


def test_next_change_is_the_next_status_still_to_come():
    s = build_schedule(T0, 10, 22, 3)
    assert next_change_at(s, None, T0) == T0 + timedelta(seconds=3)
    # Exactly when a status is reached, the one after it is next.
    assert next_change_at(s, None, T0 + timedelta(seconds=3)) == T0 + timedelta(seconds=6)
    assert next_change_at(s, None, T0 + timedelta(seconds=40)) == T0 + timedelta(seconds=96)


def test_a_delivered_or_cancelled_order_has_no_next_change():
    s = build_schedule(T0, 10, 22, 3)
    assert next_change_at(s, None, T0 + timedelta(seconds=96)) is None
    assert next_change_at(s, T0 + timedelta(seconds=4), T0 + timedelta(seconds=5)) is None
