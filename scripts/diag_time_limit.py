#!/usr/bin/env python3
"""Diagnostic tool for time limit test failures (A3).

Prints detailed execution logs for failing tests to diagnose TEST ARITHMETIC vs CODE BUG.
"""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub, make_secret_patch


def test_time_limit_mid_repo_diag():
    """Diagnose test_time_limit_mid_repo failure."""
    print("\n=== DIAGNOSTIC: test_time_limit_mid_repo ===\n")

    mock_github = MockGitHub(seed=1)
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

    # Setup
    import tempfile

    tmp_path = Path(tempfile.mkdtemp())
    db_path = tmp_path / "test.db"

    test_config = Config(
        hours=24,
        interval_hours=None,
        max_repos=3,
        max_commits_per_repo=25,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=0,
        max_seconds=5,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(db_path),
        out="data/test_run",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    fake_clock = lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    fake_sleep = lambda seconds: None

    # Recording monotonic
    call_log = []
    call_count = [0]

    def fake_monotonic():
        call_count[0] += 1
        if call_count[0] > 4:
            elapsed = 10.0
        else:
            elapsed = 0.0
        call_log.append((call_count[0], elapsed))
        return elapsed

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

    # Print diagnostics
    print("MONOTONIC CALL LOG:")
    print(f"{'Index':<8} {'Returned':<12} {'Check Type'}")
    for idx, elapsed in call_log:
        check_type = "PRE-CHECK" if elapsed < 5.0 else "EXCEEDED"
        print(f"{idx:<8} {elapsed:<12.1f} {check_type}")

    print(f"\nTOTAL MONOTONIC CALLS: {len(call_log)}")
    print("\nTRANSPORT REQUEST LOG (first 20):")
    print(f"{'Index':<8} {'Method':<8} {'Path':<40} {'Status':<8}")
    for idx, (method, path, params, status) in enumerate(mock_github.log[:20], 1):
        print(f"{idx:<8} {method:<8} {path:<40} {status:<8}")

    print(f"\nTOTAL REQUESTS: {mock_github.count}")
    print(f"SEARCH REQUESTS: {mock_github.search_count}")
    print(f"CORE REQUESTS: {mock_github.core_count}")

    print("\nRUN RESULT:")
    print(f"  status: {result.status}")
    print(f"  stop_reason: {result.stop_reason}")
    print(f"  repos: {len(result.repos)}")

    for repo in result.repos:
        print(f"\n  Repo: {repo.full_name}")
        print(f"    status: {repo.status}")
        print(f"    reason: {repo.reason}")
        print(f"    commits_scanned: {repo.commits_scanned}")


def test_time_limit_between_repos_diag():
    """Diagnose test_time_limit_between_repos failure."""
    print("\n=== DIAGNOSTIC: test_time_limit_between_repos ===\n")

    mock_github = MockGitHub(seed=1)
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add 3 repos with 1 commit each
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

    # Setup
    import tempfile

    tmp_path = Path(tempfile.mkdtemp())
    db_path = tmp_path / "test.db"

    test_config = Config(
        hours=24,
        interval_hours=None,
        max_repos=3,
        max_commits_per_repo=25,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=0,
        max_seconds=5,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(db_path),
        out="data/test_run",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    fake_clock = lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    fake_sleep = lambda seconds: None

    # Recording monotonic
    call_log = []
    call_count = [0]

    def fake_monotonic():
        call_count[0] += 1
        if call_count[0] > 5:
            elapsed = 10.0
        else:
            elapsed = 0.0
        call_log.append((call_count[0], elapsed))
        return elapsed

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

    # Print diagnostics
    print("MONOTONIC CALL LOG:")
    print(f"{'Index':<8} {'Returned':<12} {'Check Type'}")
    for idx, elapsed in call_log:
        check_type = "PRE-CHECK" if elapsed < 5.0 else "EXCEEDED"
        print(f"{idx:<8} {elapsed:<12.1f} {check_type}")

    print(f"\nTOTAL MONOTONIC CALLS: {len(call_log)}")
    print("\nTRANSPORT REQUEST LOG:")
    print(f"{'Index':<8} {'Method':<8} {'Path':<40} {'Status':<8}")
    for idx, (method, path, params, status) in enumerate(mock_github.log, 1):
        print(f"{idx:<8} {method:<8} {path:<40} {status:<8}")

    print(f"\nTOTAL REQUESTS: {mock_github.count}")

    print("\nRUN RESULT:")
    print(f"  status: {result.status}")
    print(f"  stop_reason: {result.stop_reason}")
    print(f"  repos: {len(result.repos)}")

    for repo in result.repos:
        print(f"\n  Repo: {repo.full_name}")
        print(f"    status: {repo.status}")
        print(f"    reason: {repo.reason}")


def test_search_rate_limit_diag():
    """Diagnose test_search_rate_limit_after_first_slice failure."""
    print("\n=== DIAGNOSTIC: test_search_rate_limit_after_first_slice ===\n")

    mock_github = MockGitHub(seed=1)
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repos
    for i in range(5):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i)).isoformat(), size=100
        )

    # Fail on second search request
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

    # Setup
    import tempfile

    tmp_path = Path(tempfile.mkdtemp())
    db_path = tmp_path / "test.db"

    test_config = Config(
        hours=3,
        interval_hours=None,
        max_repos=5,
        max_commits_per_repo=25,
        max_requests=200,
        max_search_requests=12,
        rate_limit_reserve=0,
        max_seconds=1800,
        slice_minutes=60,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(db_path),
        out="data/test_run",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    fake_clock = lambda: datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)
    fake_sleep = lambda seconds: None
    fake_monotonic = lambda: 0.0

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

    # Print diagnostics
    print(f"TOTAL SLICES: {len(result.slices)}")
    print("\nSLICE DETAILS:")
    for s in result.slices:
        print(f"  Slice {s.index}: searched={s.searched}, reason={s.reason}")

    print("\nRUN RESULT:")
    print(f"  status: {result.status}")
    print(f"  stop_reason: {result.stop_reason}")


if __name__ == "__main__":
    test_time_limit_mid_repo_diag()
    test_time_limit_between_repos_diag()
    test_search_rate_limit_diag()
