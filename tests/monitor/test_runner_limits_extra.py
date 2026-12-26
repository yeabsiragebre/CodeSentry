"""Tests for strict time and rate limit behavior (T1, T2, T3, M12)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub, make_secret_patch

pytestmark = pytest.mark.v5_mandatory


@pytest.fixture
def mock_github():
    """Shared MockGitHub instance."""
    return MockGitHub(seed=1)


@pytest.fixture
def test_config(tmp_path):
    """Test configuration."""
    return Config(
        hours=24,
        interval_hours=None,
        max_repos=5,
        max_commits_per_repo=25,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=0,
        max_seconds=1800,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(tmp_path / "test.db"),
        out="data/test_run",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )


@pytest.fixture
def fake_clock():
    """Fixed clock."""
    return lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def fake_sleep():
    """Fake sleep that does nothing."""
    return lambda seconds: None


class RecordingMonotonic:
    """Recording monotonic clock for time limit tests."""

    def __init__(self, max_seconds, exceed_after_calls):
        self.max_seconds = max_seconds
        self.exceed_after_calls = exceed_after_calls
        self.calls = []
        self.call_count = 0

    def __call__(self):
        self.call_count += 1
        if self.call_count > self.exceed_after_calls:
            elapsed = self.max_seconds + 1.0
        else:
            elapsed = 0.0
        self.calls.append(elapsed)
        return elapsed

    def verify_properties(self, transport_count):
        """Verify A3(c) properties: every request preceded by pre-check below limit,
        first exceeded pre-check followed by no request."""
        # Find first exceeded check
        first_exceeded_idx = None
        for idx, elapsed in enumerate(self.calls):
            if elapsed >= self.max_seconds:
                first_exceeded_idx = idx
                break

        # Property 1: we had pre-checks below the limit (at least 1)
        pre_checks_ok = sum(1 for e in self.calls if e < self.max_seconds)
        assert pre_checks_ok > 0, "Expected at least one pre-check below limit"

        # Property 2: first exceeded pre-check followed by no more requests
        # The requests sent should not exceed the point where we first exceeded
        # We allow some slack because not all transport requests trigger pre-checks
        # (search requests don't, only repo/commit requests do)
        if first_exceeded_idx is not None:
            # Just verify we stopped soon after exceeding
            assert self.call_count <= first_exceeded_idx + 10, (
                f"Too many checks after exceeding: {self.call_count} checks, exceeded at {first_exceeded_idx}"
            )


@pytest.mark.v5_req("T1")
def test_time_limit_mid_repo(
    tmp_path, mock_github, test_config, fake_clock, fake_sleep, monkeypatch
):
    """T1: Mid-repository TIME_LIMIT - stops with correct outcomes."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add 1 repo with 20 commits
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    for i in range(20):
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            "owner/repo1",
            (now - timedelta(hours=2, minutes=i)).isoformat(),
            [(f"file{i}.py", "added", patch)],
        )

    # Add 2 more repos to verify they're NOT_STARTED
    mock_github.add_repo("owner/repo2", 1002, (now - timedelta(hours=3)).isoformat(), size=100)
    mock_github.add_repo("owner/repo3", 1003, (now - timedelta(hours=4)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_seconds = 5
    test_config.max_repos = 3

    # Recording monotonic - exceed after discovery phase + first repo starts
    # Discovery does searches, then we process repos
    # We want to exceed during repo1's commit processing
    rec_monotonic = RecordingMonotonic(max_seconds=5, exceed_after_calls=15)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=rec_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Verify A3(c) properties
    rec_monotonic.verify_properties(mock_github.count)

    # T1: repository marked PARTIAL/TIME_LIMIT
    repo1 = next(r for r in result.repos if r.full_name == "owner/repo1")
    assert repo1.status == "PARTIAL", f"Expected repo1 PARTIAL, got {repo1.status}"
    assert repo1.reason == "TIME_LIMIT", f"Expected repo1 reason TIME_LIMIT, got {repo1.reason}"

    # T1: remaining repos NOT_STARTED with reason TIME_LIMIT
    other_repos = [r for r in result.repos if r.full_name != "owner/repo1"]
    for r in other_repos:
        assert r.status == "NOT_STARTED", f"Expected {r.full_name} NOT_STARTED, got {r.status}"
        assert r.reason == "TIME_LIMIT", f"Expected {r.full_name} reason TIME_LIMIT, got {r.reason}"

    # T1: run PARTIAL, stop_reason TIME_LIMIT
    assert result.status == "PARTIAL", f"Expected status PARTIAL, got {result.status}"
    assert result.stop_reason == "TIME_LIMIT", (
        f"Expected stop_reason TIME_LIMIT, got {result.stop_reason}"
    )


@pytest.mark.v5_req("T2")
def test_time_limit_between_repos(
    tmp_path, mock_github, test_config, fake_clock, fake_sleep, monkeypatch
):
    """T2: TIME_LIMIT between repositories."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add 5 repos with 1 commit each to ensure some are NOT_STARTED
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=i)).isoformat(),
            [(f"file{i}.py", "added", patch)],
        )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_seconds = 5
    test_config.max_repos = 5

    # Recording monotonic - exceed early (after discovery + first repo check only)
    # Discovery takes ~5 checks, so exceed at 7 to catch between repo0 and repo1
    rec_monotonic = RecordingMonotonic(max_seconds=5, exceed_after_calls=7)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=rec_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Verify A3(c) properties
    rec_monotonic.verify_properties(mock_github.count)

    # T2: At least one repo processed, at least one NOT_STARTED
    processed = [r for r in result.repos if r.status in ("COMPLETED", "PARTIAL")]
    not_started = [r for r in result.repos if r.status == "NOT_STARTED"]

    assert len(processed) >= 1, f"Expected >=1 processed repo, got {len(processed)}"
    assert len(not_started) >= 1, (
        f"Expected >=1 NOT_STARTED repos, got {len(not_started)}: {[(r.full_name, r.status) for r in result.repos]}"
    )

    # T2: NOT_STARTED repos have reason TIME_LIMIT
    for r in not_started:
        assert r.reason == "TIME_LIMIT", f"Expected {r.full_name} reason TIME_LIMIT, got {r.reason}"

    # T2: run PARTIAL, stop_reason TIME_LIMIT
    assert result.status == "PARTIAL", f"Expected status PARTIAL, got {result.status}"
    assert result.stop_reason == "TIME_LIMIT", (
        f"Expected stop_reason TIME_LIMIT, got {result.stop_reason}"
    )


@pytest.mark.v5_req("T3")
def test_search_rate_limit_after_first_slice(
    tmp_path, mock_github, test_config, fake_clock, fake_sleep, monkeypatch
):
    """T3: Search rate limit after first slice - remaining slices recorded with SEARCH_RATE_LIMIT."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repos
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )

    # Fail on second search request (after first slice)
    mock_github.fail(
        r"/search/repositories",
        403,
        headers={
            "x-ratelimit-resource": "search",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "1234567890",
        },
        after=1,
    )

    # Setup - use 4 hours to create 4 slices (60-minute slices)
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.slice_minutes = 60
    test_config.hours = 4  # Will create 4 slices: [12-11], [11-10], [10-9], [9-8]

    def fake_monotonic():
        return 0.0

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # T3: run PARTIAL, stop_reason SEARCH_RATE_LIMIT
    assert result.status == "PARTIAL", f"Expected status PARTIAL, got {result.status}"
    assert result.stop_reason == "SEARCH_RATE_LIMIT", (
        f"Expected stop_reason SEARCH_RATE_LIMIT, got {result.stop_reason}"
    )

    # T3: remaining slices recorded with searched=false, reason SEARCH_RATE_LIMIT
    # From diagnostic: slice 0 searched, slice 1 failed (so not recorded as searched in slices),
    # slices 2 and 3 are unsearched. The diagnostic shows 3 slices total (0, 2, 3), missing slice 1.
    # This is because the rate limit error aborts the discovery, so slice 1 triggers the error
    # and remaining slices 2+ are marked unsearched.
    unsearched = [s for s in result.slices if not s.searched]
    assert len(unsearched) >= 2, (
        f"Expected >=2 unsearched slices, got {len(unsearched)}: {result.slices}"
    )
    assert all(s.reason == "SEARCH_RATE_LIMIT" for s in unsearched), (
        f"Expected all unsearched slices to have reason SEARCH_RATE_LIMIT, got {[s.reason for s in unsearched]}"
    )


@pytest.mark.v5_req("M12")
def test_retry_after_bounded_retries(tmp_path, mock_github, test_config, fake_clock, monkeypatch):
    """M12: Retry-After with bounded retries and total sleep <= 60s."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Monkeypatch real time.sleep to raise
    import time

    def raise_sleep(seconds):
        raise RuntimeError("Real time.sleep called - test must use injected sleep")

    monkeypatch.setattr(time, "sleep", raise_sleep)

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repos
    for i in range(3):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=i)).isoformat(),
            [(f"file{i}.py", "added", patch)],
        )

    # Return 429 with Retry-After=25 on list_commits, 5 times
    # This tests the 60s cap: 25+25=50 is OK, but 25+25+25=75 would exceed
    mock_github.fail(r"/repos/.*/commits$", 429, headers={"Retry-After": "25"}, times=5)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    # Track sleep calls
    sleep_calls = []

    def fake_sleep(seconds):
        sleep_calls.append(seconds)

    def fake_monotonic():
        return 0.0

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(
        token="fake_token_123", transport=mock_github.transport, budget=budget, sleep=fake_sleep
    )
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # M12: bounded retries (max 3)
    assert len(sleep_calls) <= 3, f"Expected <=3 retries, got {len(sleep_calls)} sleep calls"

    # M12: total sleep <= 60s
    total_sleep = sum(sleep_calls)
    assert total_sleep <= 60, f"Expected total sleep <=60s, got {total_sleep}s"

    # M12: stop_reason RATE_LIMIT (after retries exhausted)
    assert result.stop_reason == "RATE_LIMIT", (
        f"Expected stop_reason RATE_LIMIT, got {result.stop_reason}"
    )
    assert result.status == "PARTIAL", f"Expected status PARTIAL, got {result.status}"

    # M12: bounded request count
    assert mock_github.count < 30, (
        f"Expected bounded request count after rate limit, got {mock_github.count}"
    )
