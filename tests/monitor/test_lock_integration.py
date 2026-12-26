"""Integration tests for lock file cleanup in run_scan_recent.

Tests that the lock file is properly cleaned up after normal runs
and after exceptions during scanning.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.lock import LockError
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
        out=str(tmp_path / "out"),
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )


@pytest.fixture
def fake_clock():
    """Fixed clock at 2026-10-27 08:00:00 UTC."""
    return lambda: datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC)


@pytest.fixture
def fake_monotonic():
    """Fake monotonic clock that never times out."""
    return lambda: 0.0


@pytest.fixture
def fake_sleep():
    """Fake sleep that does nothing."""
    return lambda seconds: None


def test_lock_removed_after_normal_run(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Lock file is removed after run_scan_recent returns normally."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add a repository
    now = datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    out_dir = tmp_path / "out"
    test_config.out = str(out_dir)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Expected lock path
    lock_path = db_path.parent / "scan_recent.lock"

    # Lock should not exist before run
    assert not lock_path.exists(), "Lock should not exist before run"

    # Run
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(out_dir),
    )

    # Lock should be removed after successful run
    assert not lock_path.exists(), "Lock should be removed after normal run"
    assert result.status in ["COMPLETED", "PARTIAL"]

    conn.close()


def test_lock_removed_after_scanner_exception(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Lock file is removed even when scanner raises an exception."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add a repository
    now = datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
    )

    # Configure mock to raise exception on commit fetch
    mock_github.fail(r"/repos/.*/commits/[a-f0-9]+$", 500, times=1)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    out_dir = tmp_path / "out"
    test_config.out = str(out_dir)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Expected lock path
    lock_path = db_path.parent / "scan_recent.lock"

    # Lock should not exist before run
    assert not lock_path.exists(), "Lock should not exist before run"

    # Run (should handle error gracefully)
    result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(out_dir),
    )

    # Lock should still be removed even after error
    assert not lock_path.exists(), "Lock should be removed even after scanner exception"
    # Run should complete with PARTIAL status (commit failed but repo was attempted)
    assert result.status == "PARTIAL"

    conn.close()


def test_second_run_blocked_by_held_lock(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Second run_scan_recent fails with LockError when lock is held."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Add a repository
    now = datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC)
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    out_dir = tmp_path / "out"
    test_config.out = str(out_dir)

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(db_path))
    migrate(conn)
    store = Store(conn, clock=fake_clock)

    # Expected lock path
    lock_path = db_path.parent / "scan_recent.lock"

    # Manually create a lock file to simulate held lock
    from app.monitor.lock import FileLock

    lock = FileLock(str(lock_path), stale_hours=6)
    lock.acquire()

    try:
        # Verify lock exists
        assert lock_path.exists(), "Lock should exist after manual acquire"

        # Second run should fail with LockError
        with pytest.raises(LockError, match="Another scan is active"):
            run_scan_recent(
                test_config,
                client=client,
                store=store,
                clock=fake_clock,
                monotonic=fake_monotonic,
                sleep=fake_sleep,
                out_dir=str(out_dir),
            )

        # Lock should still exist (not removed by failed attempt)
        assert lock_path.exists(), "Lock should remain after failed second run attempt"

    finally:
        # Clean up lock
        lock.release()
        conn.close()
