#!/usr/bin/env python3
"""
Diagnostic tool to analyze funnel behavior before V5.1 changes.
Runs the CURRENT runner through the funnel scenario and reports what happens.
"""

import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from datetime import UTC, datetime

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.scenarios import funnel_scenario


def main():
    """Run diagnostic on funnel scenario."""
    print("=" * 70)
    print("V5.1 PRE-CHANGE DIAGNOSIS: Funnel Scenario")
    print("=" * 70)
    print()

    # Build scenario
    mock_github = funnel_scenario(seed=42)

    # Set up test environment
    db_path = Path(__file__).parent.parent / "data" / "diag_funnel.db"
    db_path.parent.mkdir(exist_ok=True)

    # Clean slate
    if db_path.exists():
        db_path.unlink()

    conn = connect(str(db_path))
    migrate(conn)

    # Fake clock
    fake_clock = lambda: datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)
    store = Store(conn, fake_clock)
    fake_sleep = lambda seconds: None
    fake_monotonic = lambda: 0.0

    # Budget matching default scan_recent behavior
    budget = RequestBudget(max_requests=5000)

    # Client with mock transport
    client = GitHubClient(
        token="fake_token_123", transport=mock_github.transport, budget=budget, sleep=fake_sleep
    )

    # Mock rate limit
    now_ts = int(datetime.now(UTC).timestamp())
    mock_github.set_rate_limit("core", 5000, 4999, now_ts + 3600)
    mock_github.set_rate_limit("search", 30, 29, now_ts + 60)

    # Build config matching scan_recent defaults
    from types import SimpleNamespace

    config = SimpleNamespace(
        hours=24,
        max_repos=20,
        max_commits_per_repo=100,
        max_requests=5000,
        time_limit_seconds=300,
        max_seconds=300,
        discover_only=False,
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=str(db_path),
        lock_stale_hours=24,
        include_forks=False,
        min_stars=None,
        slice_minutes=120,
        max_search_requests=12,
        rate_limit_reserve=0,
        sampling="newest",
    )

    # Run the scan
    out_dir = Path(__file__).parent.parent / "data" / "diag_output"
    out_dir.mkdir(exist_ok=True)

    result = run_scan_recent(
        config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(out_dir),
    )

    # Analyze results
    print("FUNNEL ANALYSIS")
    print("-" * 70)
    print(f"Status: {result.status}")
    print(f"Stop reason: {result.stop_reason}")
    print(f"Repos in result: {len(result.repos)}")
    print()

    # Count outcomes
    discovered = 30  # Known from scenario
    repos_scanned = len(result.repos)

    print(f"Discovered (expected): {discovered}")
    print(f"Repos processed: {repos_scanned}")
    print()

    # Per-repository analysis
    print("PER-REPOSITORY BREAKDOWN")
    print("-" * 70)

    # Get transport log to count requests
    request_counts = {}
    for method, path, params, status in mock_github.log:
        # Extract repo from path if possible
        if "/repos/" in path:
            parts = path.split("/")
            if len(parts) >= 4:
                repo_key = f"{parts[2]}/{parts[3]}"
                request_counts[repo_key] = request_counts.get(repo_key, 0) + 1

    for i, repo in enumerate(result.repos, 1):
        commits = repo.commits_scanned
        requests = request_counts.get(repo.full_name, 0)

        print(
            f"{i:2}. {repo.full_name:20} | Status: {repo.status:15} | "
            f"Commits: {commits:2} | Requests: {requests:3} | Reason: {repo.reason or 'none'}"
        )

    print()
    print(f"Total transport requests: {mock_github.count}")
    print(f"Search requests: {mock_github.search_count}")
    print(f"Core requests: {mock_github.core_count}")
    print()

    # Identify bottleneck
    print("BOTTLENECK ANALYSIS")
    print("-" * 70)

    if repos_scanned < 20:
        if result.stop_reason == "BUDGET_EXHAUSTED":
            print("BOTTLENECK: GLOBAL_BUDGET")
            print(f"Evidence: Stopped at {repos_scanned} repos with stop_reason=BUDGET_EXHAUSTED")
        elif result.stop_reason == "TIME_LIMIT":
            print("BOTTLENECK: TIME_LIMIT")
            print(f"Evidence: Stopped at {repos_scanned} repos with stop_reason=TIME_LIMIT")
        else:
            print(f"BOTTLENECK: UNKNOWN - stopped at {repos_scanned} repos")
            print(f"Evidence: stop_reason={result.stop_reason}")

        # Check if one repo consumed most budget
        if request_counts:
            max_repo = max(request_counts.items(), key=lambda x: x[1])
            max_requests = max_repo[1]
            total_requests = sum(request_counts.values())

            if max_requests > total_requests / 2:
                print()
                print(
                    f"ONE_REPO_CONSUMED_BUDGET: {max_repo[0]} used {max_requests}/{total_requests} requests"
                )
    else:
        print("BOTTLENECK: NONE")
        print("Evidence: Processed all 20 requested repos")

    print()
    print("=" * 70)
    print("Diagnosis complete. Results saved to:", db_path)
    print("=" * 70)

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
