"""Tests for discovery module (M4, M5, M6, M7)."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.github.search import RepoSummary
from app.monitor.discovery import (
    ConfigError,
    build_query,
    default_slice_minutes,
    filter_and_select,
    plan_slices,
    plan_window,
    validate_args,
)


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M4")
def test_window_math_floor_to_minute():
    """Window math floors to the minute."""

    def fake_clock():
        return datetime(2026, 10, 24, 10, 30, 45, 123456, tzinfo=UTC)

    window = plan_window(fake_clock, 24)

    # End should be floored to minute
    assert window.end == datetime(2026, 10, 24, 10, 30, 0, tzinfo=UTC)
    # Start should be 24 hours before end
    assert window.start == datetime(2026, 10, 23, 10, 30, 0, tzinfo=UTC)
    assert window.hours == 24


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M4")
def test_hours_0_rejected():
    """--hours 0 is rejected."""
    args = SimpleNamespace(hours=0)

    with pytest.raises(ConfigError) as exc:
        validate_args(args)

    assert "hours" in str(exc.value).lower()


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M4")
def test_hours_169_rejected():
    """--hours 169 is rejected."""
    args = SimpleNamespace(hours=169)

    with pytest.raises(ConfigError) as exc:
        validate_args(args)

    assert "hours" in str(exc.value).lower()


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M4")
def test_interval_less_than_lookback_error():
    """lookback < interval raises error."""
    args = SimpleNamespace(hours=6, interval_hours=12)

    with pytest.raises(ConfigError) as exc:
        validate_args(args)

    assert "interval" in str(exc.value).lower()


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M4")
def test_interval_less_than_twice_lookback_warning():
    """lookback < 2x interval should warn (checked by caller, validated here allows it)."""
    # 12h lookback, 10h interval: 12 < 2*10 (20) but 12 >= 10
    args = SimpleNamespace(
        hours=12,
        interval_hours=10,
        max_repos=5,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=None,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out=None,
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    # Should not raise
    config = validate_args(args)
    assert config.hours == 12
    assert config.interval_hours == 10


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M5")
def test_slices_partition_exactly():
    """Slices partition the window exactly (no gaps, no overlaps)."""
    start = datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC)

    slices = plan_slices(start, end, 20)

    # Should have 3 slices (60 minutes / 20 minutes = 3)
    assert len(slices) == 3

    # Newest first
    assert slices[0].end == end
    assert slices[0].start == datetime(2026, 10, 24, 10, 40, 0, tzinfo=UTC)

    assert slices[1].end == slices[0].start
    assert slices[1].start == datetime(2026, 10, 24, 10, 20, 0, tzinfo=UTC)

    assert slices[2].end == slices[1].start
    assert slices[2].start == start

    # No gaps, no overlaps
    assert slices[2].start == start
    assert slices[0].end == end


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M5")
def test_slices_last_shorter():
    """Last slice may be shorter."""
    start = datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 10, 24, 10, 50, 0, tzinfo=UTC)

    slices = plan_slices(start, end, 20)

    # 50 minutes / 20 = 2.5, so 3 slices with last one shorter
    assert len(slices) == 3

    # Last slice (oldest) should be 10 minutes
    assert slices[2].start == start
    assert slices[2].end == datetime(2026, 10, 24, 10, 10, 0, tzinfo=UTC)
    assert (slices[2].end - slices[2].start).total_seconds() == 600


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M5")
def test_default_slice_minutes_computed():
    """Default slice size computed per D3."""
    # 1440 minutes (24 hours) / 12 requests = 120, rounded up to 120 (multiple of 5)
    assert default_slice_minutes(1440, 12) == 120

    # 720 minutes (12 hours) / 30 requests = 24, rounded up to 25
    assert default_slice_minutes(720, 30) == 25

    # 60 minutes / 12 requests = 5
    assert default_slice_minutes(60, 12) == 5

    # 30 minutes / 12 requests = 2.5, ceil = 3, round up to 5 (minimum)
    assert default_slice_minutes(30, 12) == 5


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M6")
def test_query_builder_no_fork_qualifier():
    """Query builder exact strings, no fork qualifier."""
    start = datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC)

    query = build_query(start, end)

    assert "is:public" in query
    assert "archived:false" in query
    assert "pushed:2026-10-24T10:00:00Z..2026-10-24T11:00:00Z" in query
    assert "fork:" not in query


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M6")
def test_query_builder_with_language():
    """Query builder with language term."""
    start = datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC)

    query = build_query(start, end, language="Python")

    assert "language:Python" in query


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M6")
def test_query_builder_with_size_terms():
    """Query builder with size terms."""
    start = datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC)
    end = datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC)

    query = build_query(start, end, min_size_kb=100, max_size_kb=5000)

    assert "size:>=100" in query
    assert "size:<=5000" in query


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M6")
def test_language_validated():
    """Language is validated."""
    # Valid
    args = SimpleNamespace(
        hours=24,
        interval_hours=None,
        max_repos=5,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=None,
        sampling="newest",
        language="C++",
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out=None,
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )
    config = validate_args(args)
    assert config.language == "C++"

    # Invalid
    args.language = "invalid@language"
    with pytest.raises(ConfigError) as exc:
        validate_args(args)
    assert "language" in str(exc.value).lower()


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_filter_repos_private_fork_archived_disabled():
    """select_repos filters private, fork, archived, disabled."""
    from app.monitor.discovery import Config

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=10,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = None
    repos = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=True,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=2,
            full_name="owner/repo2",
            html_url="",
            private=False,
            fork=True,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=3,
            full_name="owner/repo3",
            html_url="",
            private=False,
            fork=False,
            archived=True,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=4,
            full_name="owner/repo4",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=True,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=5,
            full_name="owner/repo5",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    from app.monitor.discovery import Slice

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    selected, _ = filter_and_select([(slice1, repos)], config)

    # Only repo5 should remain
    assert len(selected) == 1
    assert selected[0].id == 5


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_filter_repos_size_zero():
    """select_repos filters size 0."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=10,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    repos = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=0,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=2,
            full_name="owner/repo2",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    selected, _ = filter_and_select([(slice1, repos)], config)

    assert len(selected) == 1
    assert selected[0].id == 2


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_filter_repos_size_bounds():
    """select_repos filters by size bounds."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=10,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=100,
        max_size_kb=500,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    repos = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=50,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=2,
            full_name="owner/repo2",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=200,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=3,
            full_name="owner/repo3",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=600,
            language="Python",
            owner_login="owner",
        ),
    ]

    selected, _ = filter_and_select([(slice1, repos)], config)

    # Only repo2 (200) is within bounds
    assert len(selected) == 1
    assert selected[0].id == 2


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_dedupes_by_id():
    """select_repos dedupes by id (keep first)."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=10,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )
    slice2 = Slice(
        index=1,
        start=datetime(2026, 10, 24, 9, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
    )

    repos1 = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:30:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    repos2 = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T09:30:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    selected, _ = filter_and_select([(slice1, repos1), (slice2, repos2)], config)

    # Should only appear once
    assert len(selected) == 1
    assert selected[0].id == 1


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_stable_order():
    """select_repos has stable order (pushed_at desc, id asc)."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=10,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    repos = [
        RepoSummary(
            id=3,
            full_name="owner/repo3",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:30:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=2,
            full_name="owner/repo2",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    selected, _ = filter_and_select([(slice1, repos)], config)

    # Order: pushed_at desc (10:30, 10:00, 10:00), then id asc (1, 2, 3)
    assert len(selected) == 3
    assert selected[0].id == 1  # 10:30
    assert selected[1].id == 2  # 10:00, id 2
    assert selected[2].id == 3  # 10:00, id 3


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_honors_cap():
    """select_repos honors the cap."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=2,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    repos = [
        RepoSummary(
            id=i,
            full_name=f"owner/repo{i}",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        )
        for i in range(1, 6)
    ]

    selected, _ = filter_and_select([(slice1, repos)], config)

    assert len(selected) == 2


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_sampling_spread():
    """Sampling spread distributes per-slice quota."""
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=4,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="spread",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )
    slice2 = Slice(
        index=1,
        start=datetime(2026, 10, 24, 9, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
    )

    repos1 = [
        RepoSummary(
            id=1,
            full_name="owner/repo1",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:30:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=2,
            full_name="owner/repo2",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:20:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=3,
            full_name="owner/repo3",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:10:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    repos2 = [
        RepoSummary(
            id=4,
            full_name="owner/repo4",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T09:30:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
        RepoSummary(
            id=5,
            full_name="owner/repo5",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T09:20:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        ),
    ]

    selected, _ = filter_and_select([(slice1, repos1), (slice2, repos2)], config)

    # 4 repos, 2 slices: quota = ceil(4/2) = 2 per slice
    # Should take 2 from slice1 and 2 from slice2
    assert len(selected) == 4
    # First 2 should be from slice1 (newest)
    assert selected[0].id in [1, 2]
    assert selected[1].id in [1, 2]
    # Next 2 from slice2
    assert selected[2].id in [4, 5]
    assert selected[3].id in [4, 5]


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M7")
def test_sampling_newest_stops_early():
    """Sampling newest stops searching once enough are found."""
    # This is tested at the runner level, but the function supports it
    from app.monitor.discovery import Config, Slice

    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=2,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data\\CodeSentry.db",
        out="data\\recent_runs\\test",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    slice1 = Slice(
        index=0,
        start=datetime(2026, 10, 24, 10, 0, 0, tzinfo=UTC),
        end=datetime(2026, 10, 24, 11, 0, 0, tzinfo=UTC),
    )

    repos = [
        RepoSummary(
            id=i,
            full_name=f"owner/repo{i}",
            html_url="",
            private=False,
            fork=False,
            archived=False,
            disabled=False,
            default_branch="main",
            pushed_at="2026-10-24T10:00:00Z",
            size=100,
            language="Python",
            owner_login="owner",
        )
        for i in range(1, 6)
    ]

    selected, _ = filter_and_select([(slice1, repos)], config)

    # Takes first 2
    assert len(selected) == 2
    assert selected[0].id == 1
    assert selected[1].id == 2
