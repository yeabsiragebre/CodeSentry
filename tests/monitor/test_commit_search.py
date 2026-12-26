from datetime import UTC, datetime, timedelta

import pytest

from app.monitor.commit_search import (
    COMMIT_SEARCH_KEYWORDS,
    KEYWORD_SET_VERSION,
    SEARCH_RESULT_WINDOW,
    build_commit_query,
    make_search_pages,
    plan_search_pages,
    split_time_window,
)


def test_keyword_set_is_versioned_and_has_expected_size():
    assert KEYWORD_SET_VERSION == "v4"
    assert len(COMMIT_SEARCH_KEYWORDS) == 19
    assert len(set(COMMIT_SEARCH_KEYWORDS)) == 19


@pytest.mark.parametrize(
    ("total_count", "expected_pages"),
    [(0, 0), (1, 1), (100, 1), (101, 2), (1_000, 10), (1_001, 10)],
)
def test_page_planner_respects_search_result_window(total_count, expected_pages):
    pages = plan_search_pages(total_count)
    assert len(pages) == expected_pages
    assert pages == tuple(range(1, expected_pages + 1))
    assert len(pages) * 100 <= SEARCH_RESULT_WINDOW


def test_page_planner_rejects_invalid_page_size():
    with pytest.raises(ValueError):
        plan_search_pages(100, per_page=101)


def test_split_windows_are_adjacent_and_cover_the_requested_interval():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=5, minutes=30)
    windows = split_time_window(start, end, timedelta(hours=2))
    assert windows == (
        (start, start + timedelta(hours=2)),
        (start + timedelta(hours=2), start + timedelta(hours=4)),
        (start + timedelta(hours=4), end),
    )


def test_query_and_page_descriptors_preserve_keyword_and_bounds():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=1)
    query = build_commit_query("remove api key", start, end)
    assert query == ("remove api key committer-date:2026-01-01T00:00:00Z..2026-01-01T01:00:00Z")
    pages = make_search_pages("remove api key", start, end, pages=(2, 1))
    assert [page.page for page in pages] == [1, 2]
    assert all(page.query == query for page in pages)
    assert all(page.keyword_set_version == KEYWORD_SET_VERSION for page in pages)


def test_query_rejects_naive_or_reversed_bounds_and_multiline_keyword():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        build_commit_query("keyword", datetime(2026, 1, 1), start + timedelta(hours=1))
    with pytest.raises(ValueError):
        build_commit_query("keyword", start + timedelta(hours=1), start)
    with pytest.raises(ValueError):
        build_commit_query("bad\nquery", start, start + timedelta(hours=1))


def test_page_descriptors_reject_pages_outside_accessible_window():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(hours=1)
    with pytest.raises(ValueError):
        make_search_pages("keyword", start, end, pages=(11,))
