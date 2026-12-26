"""Discovery logic for V5 public repository scanning.

Pure functions for argument validation, window planning, query building, and repository selection.
No I/O or clock reads - all time values injected.
"""

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal


class ConfigError(Exception):
    """Configuration validation error."""

    pass


@dataclass
class Config:
    """Normalized configuration."""

    hours: int
    interval_hours: int | None
    max_repos: int
    max_commits_per_repo: int
    max_requests: int
    max_search_requests: int
    rate_limit_reserve: int
    max_seconds: int
    slice_minutes: int
    sampling: Literal["newest", "spread"]
    language: str | None
    min_size_kb: int | None
    max_size_kb: int | None
    db: str
    out: str
    discover_only: bool
    probe_only: bool
    lock_stale_hours: int
    allow_escalation: bool


@dataclass
class TimeWindow:
    """Time window for scanning."""

    start: datetime
    end: datetime
    hours: int


@dataclass
class Slice:
    """Time slice for search."""

    index: int
    start: datetime
    end: datetime
    searched: bool = False
    total_count: int = 0
    fetched: int = 0
    incomplete_results: bool = False
    truncated: bool = False
    requests: int = 0
    reason: str | None = None


def validate_args(args) -> Config:
    """Validate and normalize arguments.

    Args:
        args: argparse.Namespace or dict-like object

    Returns:
        Normalized Config

    Raises:
        ConfigError: If validation fails
    """
    # Hours
    hours = getattr(args, "hours", 24)
    if not (1 <= hours <= 168):
        raise ConfigError("--hours must be between 1 and 168")

    # Interval hours
    interval_hours = getattr(args, "interval_hours", None)
    if interval_hours is not None:
        if not (1 <= interval_hours <= 168):
            raise ConfigError("--interval-hours must be between 1 and 168")
        if hours < interval_hours:
            raise ConfigError("--hours must be >= --interval-hours")

    # Max repos
    max_repos = getattr(args, "max_repos", 5)
    if not (1 <= max_repos <= 200):
        raise ConfigError("--max-repos must be between 1 and 200")

    # Max commits per repo
    max_commits_per_repo = getattr(args, "max_commits_per_repo", 10)
    if not (1 <= max_commits_per_repo <= 100):
        raise ConfigError("--max-commits-per-repo must be between 1 and 100")

    # Max requests
    max_requests = getattr(args, "max_requests", 200)
    if not (1 <= max_requests <= 5000):
        raise ConfigError("--max-requests must be between 1 and 5000")

    # Max search requests
    max_search_requests = getattr(args, "max_search_requests", 12)
    if not (1 <= max_search_requests <= 30):
        raise ConfigError("--max-search-requests must be between 1 and 30")

    # Rate limit reserve
    rate_limit_reserve = getattr(args, "rate_limit_reserve", 500)
    if not (0 <= rate_limit_reserve <= 4000):
        raise ConfigError("--rate-limit-reserve must be between 0 and 4000")

    # Max seconds
    max_seconds = getattr(args, "max_seconds", 1800)
    if not (30 <= max_seconds <= 14400):
        raise ConfigError("--max-seconds must be between 30 and 14400")

    # Slice minutes
    slice_minutes = getattr(args, "slice_minutes", None)
    if slice_minutes is not None:
        if not (5 <= slice_minutes <= 1440):
            raise ConfigError("--slice-minutes must be between 5 and 1440")
    else:
        # Default: max(5, ceil(window_minutes / max_search_requests) rounded up to multiple of 5)
        slice_minutes = default_slice_minutes(hours * 60, max_search_requests)

    # Sampling
    sampling = getattr(args, "sampling", "newest")
    if sampling not in ("newest", "spread"):
        raise ConfigError("--sampling must be 'newest' or 'spread'")

    # Language
    language = getattr(args, "language", None)
    if language is not None:
        if not re.match(r"^[A-Za-z0-9+#.\- ]{1,40}$", language):
            raise ConfigError("--language must match ^[A-Za-z0-9+#.\\- ]{1,40}$")

    # Size bounds
    min_size_kb = getattr(args, "min_size_kb", None)
    max_size_kb = getattr(args, "max_size_kb", None)
    if min_size_kb is not None and min_size_kb < 0:
        raise ConfigError("--min-size-kb must be >= 0")
    if max_size_kb is not None and max_size_kb < 0:
        raise ConfigError("--max-size-kb must be >= 0")

    # Lock stale hours
    lock_stale_hours = getattr(args, "lock_stale_hours", 6)
    if not (1 <= lock_stale_hours <= 48):
        raise ConfigError("--lock-stale-hours must be between 1 and 48")

    # Paths
    db = getattr(args, "db", "data\\CodeSentry.db")
    out = getattr(args, "out", None)
    if out is None:
        # Generate default output path
        now = datetime.now(UTC)
        out = f"data\\recent_runs\\{now.strftime('%Y%m%dT%H%M%SZ')}"

    # Flags
    discover_only = getattr(args, "discover_only", False)
    probe_only = getattr(args, "probe_only", False)
    allow_escalation = getattr(args, "allow_escalation", False)

    return Config(
        hours=hours,
        interval_hours=interval_hours,
        max_repos=max_repos,
        max_commits_per_repo=max_commits_per_repo,
        max_requests=max_requests,
        max_search_requests=max_search_requests,
        rate_limit_reserve=rate_limit_reserve,
        max_seconds=max_seconds,
        slice_minutes=slice_minutes,
        sampling=sampling,
        language=language,
        min_size_kb=min_size_kb,
        max_size_kb=max_size_kb,
        db=db,
        out=out,
        discover_only=discover_only,
        probe_only=probe_only,
        lock_stale_hours=lock_stale_hours,
        allow_escalation=allow_escalation,
    )


def default_slice_minutes(window_minutes: int, max_search_requests: int) -> int:
    """Calculate default slice minutes.

    Args:
        window_minutes: Window duration in minutes
        max_search_requests: Maximum search requests

    Returns:
        Slice minutes (minimum 5, rounded up to multiple of 5)
    """
    raw = math.ceil(window_minutes / max_search_requests)
    # Round up to multiple of 5
    result = math.ceil(raw / 5) * 5
    return max(5, result)


def plan_window(clock: callable, hours: int) -> TimeWindow:
    """Plan time window for scanning.

    Args:
        clock: Callable returning current datetime
        hours: Lookback hours

    Returns:
        TimeWindow with start and end floored to the minute
    """
    now = clock()
    # Floor to the minute
    end = now.replace(second=0, microsecond=0)
    start = end - timedelta(hours=hours)

    return TimeWindow(start=start, end=end, hours=hours)


def plan_slices(window_start: datetime, window_end: datetime, slice_minutes: int) -> list[Slice]:
    """Plan time slices for search.

    Slices partition the window exactly (no gaps, no overlaps), newest first.
    The last slice may be shorter.

    Args:
        window_start: Window start time
        window_end: Window end time
        slice_minutes: Slice duration in minutes

    Returns:
        List of slices, newest first
    """
    slices = []
    current_end = window_end
    index = 0

    while current_end > window_start:
        current_start = max(window_start, current_end - timedelta(minutes=slice_minutes))
        slices.append(
            Slice(
                index=index,
                start=current_start,
                end=current_end,
            )
        )
        current_end = current_start
        index += 1

    return slices


def build_query(
    start: datetime,
    end: datetime,
    language: str | None = None,
    min_size_kb: int | None = None,
    max_size_kb: int | None = None,
) -> str:
    """Build search query.

    UNVERIFIED qualifier syntax: fix here after the first live call.

    Args:
        start: Window start time
        end: Window end time
        language: Optional language filter
        min_size_kb: Optional minimum size in KB
        max_size_kb: Optional maximum size in KB

    Returns:
        Search query string
    """
    # Format timestamps as ISO 8601 UTC
    start_str = start.strftime("%Y-%m-%dT%H:%M:%SZ")
    end_str = end.strftime("%Y-%m-%dT%H:%M:%SZ")

    # Base query (no fork qualifier - filtered client-side)
    query = f"is:public archived:false pushed:{start_str}..{end_str}"

    if language:
        query += f" language:{language}"

    if min_size_kb is not None:
        query += f" size:>={min_size_kb}"

    if max_size_kb is not None:
        query += f" size:<={max_size_kb}"

    return query


def filter_and_select(
    slices_results: list[tuple[Slice, list]], config: Config
) -> tuple[list, list[Slice]]:
    """Filter repositories and select based on sampling strategy.

    Client-side filters: drop private, fork, archived, disabled, size == 0,
    and repositories outside size bounds. Dedupe by repository id (keep first).
    Order within slice: pushed_at descending then id ascending.

    Args:
        slices_results: List of (Slice, repos) tuples from search
        config: Configuration

    Returns:
        Tuple of (selected_repos, updated_slices)
    """
    # Process each slice
    filtered_by_slice = []
    updated_slices = []

    for slice_obj, repos in slices_results:
        # Filter
        filtered = []
        for repo in repos:
            # Skip private
            if repo.private:
                continue
            # Skip fork
            if repo.fork:
                continue
            # Skip archived
            if repo.archived:
                continue
            # Skip disabled
            if repo.disabled:
                continue
            # Skip size 0
            if repo.size == 0:
                continue
            # Check size bounds
            if config.min_size_kb is not None and repo.size < config.min_size_kb:
                continue
            if config.max_size_kb is not None and repo.size > config.max_size_kb:
                continue

            filtered.append(repo)

        # Sort: pushed_at desc, then id asc
        filtered.sort(
            key=lambda r: (
                -datetime.fromisoformat(r.pushed_at.replace("Z", "+00:00")).timestamp(),
                r.id,
            )
        )

        filtered_by_slice.append(filtered)
        updated_slices.append(slice_obj)

    # Dedupe across all slices (keep first occurrence)
    seen_ids = set()
    all_filtered = []
    for filtered in filtered_by_slice:
        for repo in filtered:
            if repo.id not in seen_ids:
                seen_ids.add(repo.id)
                all_filtered.append(repo)

    # Select based on sampling
    if config.sampling == "newest":
        # Take first max_repos
        selected = all_filtered[: config.max_repos]
    else:
        # Spread: distribute quota across slices
        searched_slices = len(filtered_by_slice)
        if searched_slices == 0:
            selected = []
        else:
            quota_per_slice = math.ceil(config.max_repos / searched_slices)
            selected = []
            selected_ids = set()

            # Take quota from each slice
            for filtered in filtered_by_slice:
                for repo in filtered[:quota_per_slice]:
                    if repo.id not in selected_ids and len(selected) < config.max_repos:
                        selected_ids.add(repo.id)
                        selected.append(repo)

            # Fill rest newest-first if needed
            for repo in all_filtered:
                if repo.id not in selected_ids and len(selected) < config.max_repos:
                    selected_ids.add(repo.id)
                    selected.append(repo)

    return selected, updated_slices
