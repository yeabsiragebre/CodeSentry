"""Tests for runner discovery phase - step 5a."""

from datetime import UTC, datetime, timedelta

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub

pytestmark = pytest.mark.v5_mandatory


@pytest.fixture
def mock_github():
    """Create MockGitHub instance."""
    return MockGitHub(seed=42)


@pytest.fixture
def test_config():
    """Create test configuration."""
    return Config(
        hours=24,
        interval_hours=None,
        max_repos=5,
        max_commits_per_repo=10,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=500,
        max_seconds=1800,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db="data/test.db",
        out="data/test_run",
        discover_only=True,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )


@pytest.fixture
def fake_clock():
    """Create fake clock."""
    base = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    return lambda: base


@pytest.fixture
def fake_monotonic():
    """Create fake monotonic clock."""
    return lambda: 1000.0


@pytest.fixture
def fake_sleep():
    """Create fake sleep."""
    return lambda s: None


def test_slice_records_correct(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Slice records have correct D4 fields."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("user/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    mock_github.add_repo("user/repo2", 1002, (now - timedelta(hours=12)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    # Check slices
    assert len(result.slices) > 0
    for slice_rec in result.slices:
        assert hasattr(slice_rec, "index")
        assert hasattr(slice_rec, "start")
        assert hasattr(slice_rec, "end")
        assert hasattr(slice_rec, "searched")
        assert hasattr(slice_rec, "total_count")
        assert hasattr(slice_rec, "fetched")
        assert hasattr(slice_rec, "incomplete_results")
        assert hasattr(slice_rec, "truncated")
        assert hasattr(slice_rec, "requests")


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M13")
def test_truncated_flag_when_total_exceeds_fetched(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Truncated flag set when total_count > fetched (M13)."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add one repository
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("user/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Set truncation
    mock_github.truncate_search(1500)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    # Check truncation flag
    searched_slices = [s for s in result.slices if s.searched]
    assert any(s.truncated for s in searched_slices)


def test_search_422_fails_with_search_error(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """422 response results in FAILED with SEARCH_ERROR stop reason."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Configure failure
    mock_github.fail(r"/search/repositories", 422)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    assert result.status == "FAILED"
    assert result.stop_reason == "SEARCH_ERROR"


def test_search_rate_limit_stops_with_search_rate_limit(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Search rate limit stops searching and sets SEARCH_RATE_LIMIT."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Set low search rate limit
    reset_time = int((datetime.now(UTC) + timedelta(minutes=1)).timestamp())
    mock_github.set_rate_limit("search", 30, 0, reset_time)

    # Add repository
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("user/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Configure failure on second search
    mock_github.fail(
        r"/search/repositories",
        403,
        headers={"x-ratelimit-resource": "search", "x-ratelimit-remaining": "0"},
        times=1,
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    assert result.stop_reason == "SEARCH_RATE_LIMIT"


def test_401_fails_with_auth_error(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """401 response results in FAILED with AUTH_ERROR."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Configure failure
    mock_github.fail(r"/search/repositories", 401)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    assert result.status == "FAILED"
    assert result.stop_reason == "AUTH_ERROR"


def test_zero_repos_completes_with_no_repos(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Zero selected repositories results in COMPLETED with NO_REPOS."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # No repositories added

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    assert result.status == "COMPLETED"
    assert result.stop_reason == "NO_REPOS"


def test_sampling_newest_stops_early(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Sampling newest stops searching once enough repos found."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add more repos than max_repos, spread across time
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(10):
        mock_github.add_repo(
            f"user/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )

    # Setup with max_repos=3
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    test_config.max_repos = 3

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

    assert result.discovered >= 3
    assert result.selected == 3
    # Should have stopped searching some slices
    unsearched = [s for s in result.slices if not s.searched]
    assert len(unsearched) > 0
    assert any(s.reason == "ENOUGH" for s in unsearched)


def test_private_fork_archived_filtered(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Private, fork, and archived repositories are filtered."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories with various flags
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo(
        "user/repo1", 1001, (now - timedelta(hours=1)).isoformat(), size=100, private=True
    )
    mock_github.add_repo(
        "user/repo2", 1002, (now - timedelta(hours=2)).isoformat(), size=100, fork=True
    )
    mock_github.add_repo(
        "user/repo3", 1003, (now - timedelta(hours=3)).isoformat(), size=100, archived=True
    )
    mock_github.add_repo("user/repo4", 1004, (now - timedelta(hours=4)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    # Only repo4 should be discovered
    assert result.discovered == 1


def test_transport_count_equals_budget_count(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Transport count equals budget count (I6)."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("user/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Run
    run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out"),
    )

    # Check I6: budget count == transport count
    assert budget.requests_sent == mock_github.search_count


def test_scan_run_has_window_repos_and_budget_cap(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """scan_runs row has window, repos_discovered and budget_cap."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add repositories
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    mock_github.add_repo("user/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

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

    # Check database row
    cursor = store.conn.execute(
        "SELECT window_start, window_end, repos_discovered, budget_cap FROM scan_runs WHERE run_id = ?",
        (result.run_id,),
    )
    row = cursor.fetchone()
    assert row is not None
    assert row[0] is not None  # window_start
    assert row[1] is not None  # window_end
    assert row[2] == result.discovered  # repos_discovered
    assert row[3] == 200  # budget_cap
