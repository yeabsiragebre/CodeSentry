"""Offline tests for hourly scheduler timing and shutdown."""

from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from app.monitor.scheduler import next_hour_boundary, plan_hourly_window, run_hourly


def test_next_hour_boundary_is_utc_and_strictly_future():
    local = datetime.fromisoformat("2026-12-12T14:30:15+03:00")
    assert next_hour_boundary(local) == datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
    assert next_hour_boundary(datetime(2026, 12, 12, 12, 0, tzinfo=UTC)) == datetime(
        2026, 12, 12, 13, 0, tzinfo=UTC
    )


def test_hourly_scheduler_runs_immediately_then_waits_and_stops():
    now = [datetime(2026, 12, 12, 12, 30, tzinfo=UTC)]
    event = Event()
    runs = []
    waits = []

    def run_once():
        runs.append(now[0])

    def wait(seconds):
        waits.append(seconds)
        now[0] = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)
        event.set()
        return True

    run_hourly(run_once, stop_event=event, clock=lambda: now[0], wait=wait)

    assert len(runs) == 1
    assert waits == [1800.0]


def test_scheduler_rejects_naive_clock_value():
    with pytest.raises(ValueError, match="timezone-aware"):
        next_hour_boundary(datetime(2026, 12, 12, 12, 0))


def test_hourly_window_uses_bounded_overlap_after_previous_end():
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    previous_end = now - timedelta(hours=1)
    start, end, gap = plan_hourly_window(
        now,
        previous_window_end=previous_end,
        lookback=timedelta(hours=24),
        overlap=timedelta(minutes=15),
    )
    assert start == previous_end - timedelta(minutes=15)
    assert end == now
    assert gap is None


def test_hourly_window_reports_gap_when_downtime_exceeds_lookback():
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    previous_end = now - timedelta(hours=48)
    start, end, gap = plan_hourly_window(
        now,
        previous_window_end=previous_end,
        lookback=timedelta(hours=24),
        overlap=timedelta(minutes=15),
    )
    assert start == now - timedelta(hours=24)
    assert gap == (previous_end - timedelta(minutes=15), start)
    assert end == now
