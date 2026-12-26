"""Small sequential hourly scheduler for the V6 commit-search runner."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Event

logger = logging.getLogger(__name__)


def next_hour_boundary(now: datetime) -> datetime:
    """Return the next UTC hour boundary strictly after ``now``."""
    if now.tzinfo is None:
        raise ValueError("scheduler clock must return a timezone-aware datetime")
    current = now.astimezone(UTC)
    return current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def plan_hourly_window(
    now: datetime,
    *,
    previous_window_end: datetime | None,
    lookback: timedelta,
    overlap: timedelta,
) -> tuple[datetime, datetime, tuple[datetime, datetime] | None]:
    """Plan a bounded next window with overlap and an explicit downtime gap."""
    if now.tzinfo is None or (
        previous_window_end is not None and previous_window_end.tzinfo is None
    ):
        raise ValueError("scheduler timestamps must be timezone-aware")
    if lookback <= timedelta(0) or overlap < timedelta(0):
        raise ValueError("lookback must be positive and overlap cannot be negative")
    end = now.astimezone(UTC)
    lower_bound = end - lookback
    if previous_window_end is None:
        return lower_bound, end, None
    desired_start = previous_window_end.astimezone(UTC) - overlap
    if desired_start >= end:
        return lower_bound, end, None
    start = max(lower_bound, min(desired_start, end))
    gap = (desired_start, start) if start > desired_start else None
    return start, end, gap


def run_hourly(
    run_once: Callable[[], object],
    *,
    stop_event: Event,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    wait: Callable[[float], bool] | None = None,
) -> None:
    """Run immediately, then at UTC hour boundaries until stopped.

    Calls are sequential, so this process cannot overlap its own parent runs.
    Startup performs one catch-up scan after downtime. The scan runner persists
    its own run/task state and can resume partial runs through its CLI.
    """
    if wait is None:
        wait = stop_event.wait
    while not stop_event.is_set():
        try:
            run_once()
        except Exception:
            logger.exception("Hourly commit-search run failed")
        if stop_event.is_set():
            break
        now = clock().astimezone(UTC)
        seconds = (next_hour_boundary(now) - now).total_seconds()
        if seconds > 0 and wait(seconds):
            break
