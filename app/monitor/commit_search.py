"""Deterministic planning primitives for GitHub commit-message search."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil

KEYWORD_SET_VERSION = "v4"
COMMIT_SEARCH_KEYWORDS: tuple[str, ...] = (
    "remove api key",
    "remove secret",
    "remove token",
    "openai api key",
    "hardcoded api key",
    "api_key",
    "committed by mistake",
    "SECRET_KEY",
    "ACCESS_TOKEN",
    "PRIVATE_KEY",
    "gemini api",
    "claude api",
    "replicate token",
    "anthropic key",
    "revoke token",
    "delete api key",
    "remove hardcoded",
    "removed credentials",
    "cleanup secrets",
)

DEFAULT_PER_PAGE = 100
SEARCH_RESULT_WINDOW = 1_000


@dataclass(frozen=True)
class SearchPage:
    """One idempotent commit-search page request."""

    keyword: str
    window_start: datetime
    window_end: datetime
    page: int
    per_page: int = DEFAULT_PER_PAGE
    keyword_set_version: str = KEYWORD_SET_VERSION

    @property
    def query(self) -> str:
        return build_commit_query(self.keyword, self.window_start, self.window_end)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Search window datetimes must be timezone-aware")
    return value.astimezone(UTC)


def build_commit_query(keyword: str, start: datetime, end: datetime) -> str:
    """Build a bounded GitHub commit search query for one keyword and window."""
    if not keyword or any(char in keyword for char in "\r\n"):
        raise ValueError("keyword must be a non-empty single-line phrase")
    start_utc = _utc(start)
    end_utc = _utc(end)
    if start_utc >= end_utc:
        raise ValueError("search window start must be earlier than end")
    return (
        f"{keyword} committer-date:{start_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}.."
        f"{end_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    )


def split_time_window(
    start: datetime, end: datetime, max_span: timedelta
) -> tuple[tuple[datetime, datetime], ...]:
    """Split a bounded interval into consecutive, non-overlapping UTC windows."""
    start_utc = _utc(start)
    end_utc = _utc(end)
    if start_utc >= end_utc:
        raise ValueError("search window start must be earlier than end")
    if max_span <= timedelta(0):
        raise ValueError("max_span must be positive")

    windows: list[tuple[datetime, datetime]] = []
    cursor = start_utc
    while cursor < end_utc:
        next_end = min(cursor + max_span, end_utc)
        windows.append((cursor, next_end))
        cursor = next_end
    return tuple(windows)


def plan_search_pages(
    total_count: int,
    *,
    per_page: int = DEFAULT_PER_PAGE,
    result_window: int = SEARCH_RESULT_WINDOW,
) -> tuple[int, ...]:
    """Return accessible pages without exceeding GitHub's query result window."""
    if total_count < 0:
        raise ValueError("total_count must be non-negative")
    if not 1 <= per_page <= 100:
        raise ValueError("per_page must be between 1 and 100")
    if result_window <= 0:
        raise ValueError("result_window must be positive")
    count = min(total_count, result_window)
    return tuple(range(1, ceil(count / per_page) + 1)) if count else ()


def make_search_pages(
    keyword: str,
    start: datetime,
    end: datetime,
    *,
    pages: tuple[int, ...],
    per_page: int = DEFAULT_PER_PAGE,
) -> tuple[SearchPage, ...]:
    """Create validated task descriptors for selected pages."""
    # Validate the shared query and page-size constraints even for an empty page set.
    build_commit_query(keyword, start, end)
    if not 1 <= per_page <= 100:
        raise ValueError("per_page must be between 1 and 100")
    max_page = ceil(SEARCH_RESULT_WINDOW / per_page)
    if any(page < 1 or page > max_page for page in pages):
        raise ValueError(f"pages must be between 1 and {max_page}")
    if len(set(pages)) != len(pages):
        raise ValueError("pages must be unique")
    start_utc, end_utc = _utc(start), _utc(end)
    return tuple(SearchPage(keyword, start_utc, end_utc, page, per_page) for page in sorted(pages))
