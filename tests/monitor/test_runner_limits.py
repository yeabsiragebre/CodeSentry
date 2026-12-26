"""Tests for runner limits handling (Step 5c).

M10: Budget exhaustion - transport count == cap, nothing sent after
M11: Rate limit handling - PARTIAL with RATE_LIMIT
M12: TIME_LIMIT handling
"""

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
        max_commits_per_repo=10,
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
    """Fixed clock at 2026-10-25 12:00:00 UTC."""
    return lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def fake_monotonic():
    """Fake monotonic clock that never times out."""
    return lambda: 0.0


@pytest.fixture
def fake_sleep():
    """Fake sleep that does nothing."""
    return lambda seconds: None


@pytest.mark.v5_req("M10")
def test_budget_exhaustion_m10(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M10: Budget exhaustion - transport count <= cap, budget stops processing."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add 5 repositories to ensure we hit budget
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=2 + i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        # Add 2 commits each to increase request count
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i)).isoformat(),
            [("config.py", "added", patch)],
        )
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i, minutes=30)).isoformat(),
            [("config2.py", "added", patch)],
        )

    # Setup with very low budget to interrupt mid-repo
    # Arithmetic: 3 search + 3 complete repos (3×3=9) + 1 list_commits for repo3 + 1 get_commit = 14
    # Result: repos 0-2 complete, repo3 interrupted mid-scan (BUDGET_EXHAUSTED), repo4 not started
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_requests = 14  # Will exhaust during repo3's commit loop
    test_config.max_repos = 5

    budget = RequestBudget(max_requests=14)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # D6: scan requests == budget cap exactly and zero requests after it
    assert budget.requests_sent == 14, f"Expected exactly 14 requests, got {budget.requests_sent}"
    # D6: scan requests == budget cap exactly and zero requests after it
    assert mock_github.count == 14, (
        f"Expected exactly 14 transport requests, got {mock_github.count}"
    )
    # I6: budget.requests_sent matches transport count
    assert budget.requests_sent == mock_github.count

    # D6: interrupted repository gets status BUDGET_EXHAUSTED
    statuses = [r.status for r in result.repos]
    assert "BUDGET_EXHAUSTED" in statuses, f"Expected BUDGET_EXHAUSTED in {statuses}"

    # D6: every selected repository not reached gets NOT_STARTED with reason BUDGET, names listed
    not_started = [r for r in result.repos if r.status == "NOT_STARTED"]
    assert len(not_started) > 0, "Expected NOT_STARTED repos"
    for repo in not_started:
        # D6: NOT_STARTED repos have reason BUDGET
        assert repo.reason == "BUDGET", (
            f"NOT_STARTED repo {repo.full_name} should have reason BUDGET"
        )
        # D6: names listed in run result
        assert repo.full_name.startswith("owner/repo"), f"Repo name not listed: {repo.full_name}"


def test_budget_boundary_m10b(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M10b: Budget exhaustion at exact repo boundary - no BUDGET_EXHAUSTED, last repo NOT_STARTED."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add 5 repositories to ensure we hit budget
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=2 + i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        # Add 2 commits each to increase request count
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i)).isoformat(),
            [("config.py", "added", patch)],
        )
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i, minutes=30)).isoformat(),
            [("config2.py", "added", patch)],
        )

    # Setup with budget that lands exactly on repo boundary
    # Arithmetic: 3 search + 4 complete repos (4×3=12) = 15
    # Result: repos 0-3 complete, repo4 never starts (boundary case)
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_requests = 15  # Lands exactly on boundary after 4 repos
    test_config.max_repos = 5

    budget = RequestBudget(max_requests=15)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # D6: budget exhausted exactly at repo boundary
    assert budget.requests_sent == 15, f"Expected exactly 15 requests, got {budget.requests_sent}"
    assert mock_github.count == 15, (
        f"Expected exactly 15 transport requests, got {mock_github.count}"
    )
    assert budget.requests_sent == mock_github.count

    # D6: boundary case - no interrupted repo (no BUDGET_EXHAUSTED)
    statuses = [r.status for r in result.repos]
    assert "BUDGET_EXHAUSTED" not in statuses, (
        f"Boundary case should not have BUDGET_EXHAUSTED, got {statuses}"
    )

    # D6: last repo is NOT_STARTED (budget exhausted before it could start)
    not_started = [r for r in result.repos if r.status == "NOT_STARTED"]
    assert len(not_started) == 1, f"Expected 1 NOT_STARTED repo at boundary, got {len(not_started)}"
    assert not_started[0].full_name == "owner/repo4"
    assert not_started[0].reason == "BUDGET"

    # D7: result reflects budget stop
    assert result.stop_reason == "BUDGET"
    assert result.status == "PARTIAL"


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M11")
def test_rate_limit_handling_m11(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M11: Rate limit handling during scan - stops gracefully."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(3):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=2 + i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i)).isoformat(),
            [("config.py", "added", patch)],
        )

    # Configure rate limit error on list commits endpoint
    # Will fail multiple times to ensure we hit it during scanning
    mock_github.fail(
        r"/repos/.*/commits$",  # List commits endpoint (not individual commit)
        403,
        headers={
            "x-ratelimit-resource": "core",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "1234567890",
        },
        times=10,  # Fail multiple times
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run - should hit rate limit immediately when trying to list commits
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # D7: rate limit stop sets stop_reason to RATE_LIMIT
    assert result.stop_reason == "RATE_LIMIT", (
        f"Expected stop_reason RATE_LIMIT, got {result.stop_reason}"
    )
    # D7: run status PARTIAL on rate limit
    assert result.status == "PARTIAL", f"Expected PARTIAL status, got {result.status}"
    # D7: rate limit stops processing (bounded request count)
    assert len(result.repos) < 3 or any(
        r.status in ["PARTIAL", "NOT_STARTED"] for r in result.repos
    ), (
        f"Expected bounded request count to stop processing, got {[(r.full_name, r.status) for r in result.repos]}"
    )


def test_time_limit_handling_m12(
    tmp_path, mock_github, test_config, fake_clock, fake_sleep, monkeypatch
):
    """M12: TIME_LIMIT handling with injected monotonic clock."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=2 + i)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=2 + i)).isoformat(),
            [("config.py", "added", patch)],
        )

    # Setup with short time limit
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_seconds = 5  # Very short - 5 seconds
    test_config.max_repos = 5

    # Monotonic clock that simulates time passing rapidly
    # Call sequence with D6 per-request checks:
    # 1=start_time, 2=before repo0, 3=before list_commits(repo0), 4=before get_commit(repo0)
    # 5=before repo1 (exceeds) -> only repo0 scanned, 4 NOT_STARTED
    call_count = [0]

    def fake_monotonic():
        call_count[0] += 1
        # After 4 calls (start + repo check + list + get), exceed limit
        if call_count[0] > 4:
            return 10.0  # Exceeded 5 second limit
        return 0.0

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # D7: time limit stop sets stop_reason to TIME_LIMIT, run is PARTIAL
    assert result.stop_reason == "TIME_LIMIT", (
        f"Expected stop_reason TIME_LIMIT, got {result.stop_reason}"
    )
    assert result.status == "PARTIAL"

    # D7: every selected repo is accounted for in the result
    assert len(result.repos) == 5, [(r.full_name, r.status) for r in result.repos]

    # D7: repos reached before the limit were processed; the rest are NOT_STARTED/TIME_LIMIT
    processed = [r for r in result.repos if r.status != "NOT_STARTED"]
    not_started = [r for r in result.repos if r.status == "NOT_STARTED"]
    assert len(processed) == 1, f"Expected 1 processed repo (repo0 scanned), got {len(processed)}"
    assert len(not_started) == 4
    assert all(r.reason == "TIME_LIMIT" for r in not_started)


def test_search_request_cap(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Search request cap is enforced."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add many slices worth of data
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(20):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )

    # Setup with low search cap
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_search_requests = 5

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # D6: search request cap enforced (max_search_requests)
    assert mock_github.search_count <= 5

    # D6: slices beyond search cap not searched
    unsearched = [s for s in result.slices if not s.searched]
    assert len(unsearched) > 0
