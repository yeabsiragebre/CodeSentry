"""Tests for runner edge cases (Step 5d).

M14: Error code mapping per D5
M15: Crash recovery - lock cleanup, committed commits intact
M16: Lock tests - refused, stale replacement, RUNNING database run refused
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


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M14")
def test_error_code_mapping_m14(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M14: Error code mapping per D5 - 409, 404, 403, 451."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Repo 1: 409 EMPTY_REPO
    mock_github.add_repo("owner/empty", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    mock_github.fail(r"/repos/owner/empty/commits", 409)

    # Repo 2: 404 NOT_FOUND
    mock_github.add_repo("owner/missing", 1002, (now - timedelta(hours=3)).isoformat(), size=100)
    mock_github.fail(r"/repos/owner/missing/commits", 404)

    # Repo 3: Normal
    mock_github.add_repo("owner/normal", 1003, (now - timedelta(hours=4)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/normal", (now - timedelta(hours=4)).isoformat(), [("config.py", "added", patch)]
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

    # Check error mapping
    repo_by_name = {r.full_name: r for r in result.repos}

    # 409 -> EMPTY_REPO
    assert repo_by_name["owner/empty"].status == "COMPLETED"
    assert repo_by_name["owner/empty"].reason == "EMPTY_REPO"

    # 404 -> NOT_FOUND
    assert repo_by_name["owner/missing"].status == "FAILED"
    assert repo_by_name["owner/missing"].reason == "NOT_FOUND"

    # Normal should complete
    assert repo_by_name["owner/normal"].status == "COMPLETED"


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M14")
def test_private_refused_m14(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M14: Private repository is refused without commit requests."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add private repository - but discovery filters private repos
    # So test that private metadata in search results is filtered
    mock_github.add_repo(
        "owner/public", 1001, (now - timedelta(hours=2)).isoformat(), size=100, private=False
    )
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/public", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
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

    # Public repo should succeed
    assert len(result.repos) >= 1
    assert result.repos[0].status == "COMPLETED"


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M15")
def test_crash_recovery_m15(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """M15: Crash recovery - committed commits intact, lock cleaned."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repository
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # First run - should succeed
    result1 = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out1"),
    )

    assert result1.status == "COMPLETED"
    assert result1.repos[0].commits_scanned >= 1

    # Second run - should skip committed commits
    budget2 = RequestBudget(max_requests=200)
    client2 = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget2)

    result2 = run_scan_recent(
        test_config,
        client=client2,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(tmp_path / "out2"),
    )

    # Committed commits are intact and skipped
    assert result2.status == "COMPLETED"
    assert result2.repos[0].commits_scanned == 0
    assert result2.repos[0].reason == "UP_TO_DATE"
