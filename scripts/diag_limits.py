"""Diagnostic script for runner limit handling (M10/M11/M12).

Runs the exact scenarios from test_runner_limits.py to diagnose:
- M10: Budget exhaustion (why 18 requests instead of 15, missing statuses)
- M11: Rate limit handling (why stop_reason is None)
- M12: Time limit handling (why stop_reason is None)

Outputs detailed request logs and tracking state without secrets.
"""

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

# Add app to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub, make_secret_patch


def classify_request(method: str, path: str) -> str:
    """Classify request type."""
    if "/search/repositories" in path:
        return "SEARCH"
    elif "/rate_limit" in path:
        return "PROBE"
    else:
        return "CORE"


def run_m10_scenario():
    """M10: Budget exhaustion scenario."""
    print("=" * 80)
    print("M10: Budget Exhaustion Scenario")
    print("=" * 80)

    with TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        mock_github = MockGitHub(seed=1)

        # Setup: 5 repos, 2 commits each, budget cap 15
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
            mock_github.add_commit(
                f"owner/repo{i}",
                (now - timedelta(hours=2 + i, minutes=30)).isoformat(),
                [("config2.py", "added", patch)],
            )

        # Config
        config = Config(
            hours=24,
            interval_hours=None,
            max_repos=5,
            max_commits_per_repo=10,
            max_requests=15,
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

        budget = RequestBudget(max_requests=15)
        client = GitHubClient(
            token="fake_token_123", transport=mock_github.transport, budget=budget
        )
        conn = connect(str(tmp_path / "test.db"))
        migrate(conn)
        store = Store(conn, clock=lambda: now)

        os.environ["GITHUB_TOKEN"] = "fake_token_123"

        print(f"\nConfig: max_requests={config.max_requests}")
        print(f"Budget: cap={budget.max_requests}")
        print("Repos: 5 repos, 2 commits each")

        # Run
        result = run_scan_recent(
            config,
            client=client,
            store=store,
            clock=lambda: now,
            monotonic=lambda: 0.0,
            sleep=lambda s: None,
            out_dir=str(tmp_path / "out"),
        )

        # Analyze requests
        print(f"\nRequest Log (total={mock_github.count}):")
        print(f"{'#':<4} {'Class':<8} {'Method':<6} {'Path':<40} {'Status':<6} {'Note'}")
        print("-" * 100)

        scan_requests = 0
        for i, (method, path, headers, status) in enumerate(mock_github.log):
            req_class = classify_request(method, path)
            if req_class in ["SEARCH", "CORE"]:
                scan_requests += 1

            # Mark first request after cap
            note = ""
            if scan_requests == 16 and req_class in ["SEARCH", "CORE"]:
                note = "<<< FIRST AFTER CAP"

            # Truncate path for display
            path_display = path[:40]
            print(f"{i + 1:<4} {req_class:<8} {method:<6} {path_display:<40} {status:<6} {note}")

        print("\nCounts:")
        print(f"  budget.requests_sent: {budget.requests_sent}")
        print(f"  scan_requests (search+core): {scan_requests}")
        print(f"  mock_github.count: {mock_github.count}")
        print(f"  mock_github.search_count: {mock_github.search_count}")

        print("\nRunResult:")
        print(f"  status: {result.status}")
        print(f"  stop_reason: {result.stop_reason}")
        print(f"  repos ({len(result.repos)}):")
        for r in result.repos:
            print(f"    - {r.full_name}: status={r.status}, reason={r.reason}")

        not_started = [r.full_name for r in result.repos if r.status == "NOT_STARTED"]
        print(f"  NOT_STARTED repos: {not_started}")

        # Close connection before cleanup
        conn.close()

        # Root cause analysis
        print("\nM10 ROOT CAUSE:")
        if budget.requests_sent > 15:
            probe_count = mock_github.count - scan_requests
            print(f"  Budget sent {budget.requests_sent} requests (not 15).")
            print(f"  Probe requests: {probe_count}")
            if probe_count > 0:
                print("  -> Test counts probes; D11 says scan requests EXCLUDE /rate_limit probes")
            else:
                print("  -> Runner overshoot: sends requests after cap reached")
        if "BUDGET_EXHAUSTED" not in [r.status for r in result.repos]:
            print("  No BUDGET_EXHAUSTED status set on interrupted repo")
        if len(not_started) == 0:
            print("  No NOT_STARTED repos (unreached repos not marked)")


def run_m11_scenario():
    """M11: Rate limit handling scenario."""
    print("\n" + "=" * 80)
    print("M11: Rate Limit Handling Scenario")
    print("=" * 80)

    with TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        mock_github = MockGitHub(seed=1)

        # Setup: 3 repos, rate limit on commits endpoint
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

        mock_github.fail(
            r"/repos/.*/commits$",
            403,
            headers={
                "x-ratelimit-resource": "core",
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": "1234567890",
            },
            times=10,
        )

        config = Config(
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

        budget = RequestBudget(max_requests=200)
        client = GitHubClient(
            token="fake_token_123", transport=mock_github.transport, budget=budget
        )
        conn = connect(str(tmp_path / "test.db"))
        migrate(conn)
        store = Store(conn, clock=lambda: now)

        os.environ["GITHUB_TOKEN"] = "fake_token_123"

        print("\nConfig: rate limit error on /repos/.*/commits (403 x10)")

        # Run
        result = run_scan_recent(
            config,
            client=client,
            store=store,
            clock=lambda: now,
            monotonic=lambda: 0.0,
            sleep=lambda s: None,
            out_dir=str(tmp_path / "out"),
        )

        print("\nRunResult:")
        print(f"  status: {result.status}")
        print(f"  stop_reason: {result.stop_reason}")
        print(f"  repos ({len(result.repos)}):")
        for r in result.repos:
            print(f"    - {r.full_name}: status={r.status}, reason={r.reason}")

        # Close connection before cleanup
        conn.close()

        print("\nM11 ROOT CAUSE:")
        if result.stop_reason is None:
            print("  stop_reason is None (not 'RATE_LIMIT')")
            print(
                "  -> Exception handler doesn't set stop_reason, or sets on wrong object, or overwritten"
            )
        elif result.stop_reason != "RATE_LIMIT":
            print(f"  stop_reason is '{result.stop_reason}' (not 'RATE_LIMIT')")


def run_m12_scenario():
    """M12: Time limit handling scenario."""
    print("\n" + "=" * 80)
    print("M12: Time Limit Handling Scenario")
    print("=" * 80)

    with TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        mock_github = MockGitHub(seed=1)

        # Setup: 5 repos, short time limit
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

        config = Config(
            hours=24,
            interval_hours=None,
            max_repos=5,
            max_commits_per_repo=10,
            max_requests=200,
            max_search_requests=12,
            rate_limit_reserve=0,
            max_seconds=5,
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

        call_count = [0]

        def fake_monotonic():
            call_count[0] += 1
            if call_count[0] > 3:
                return 10.0
            return 0.0

        budget = RequestBudget(max_requests=200)
        client = GitHubClient(
            token="fake_token_123", transport=mock_github.transport, budget=budget
        )
        conn = connect(str(tmp_path / "test.db"))
        migrate(conn)
        store = Store(conn, clock=lambda: now)

        os.environ["GITHUB_TOKEN"] = "fake_token_123"

        print("\nConfig: max_seconds=5, fake_monotonic exceeds after 3 calls")

        # Run
        result = run_scan_recent(
            config,
            client=client,
            store=store,
            clock=lambda: now,
            monotonic=fake_monotonic,
            sleep=lambda s: None,
            out_dir=str(tmp_path / "out"),
        )

        print("\nRunResult:")
        print(f"  status: {result.status}")
        print(f"  stop_reason: {result.stop_reason}")
        print(f"  repos ({len(result.repos)}):")
        for r in result.repos:
            print(f"    - {r.full_name}: status={r.status}, reason={r.reason}")

        not_started = [r.full_name for r in result.repos if r.status == "NOT_STARTED"]
        print(f"  NOT_STARTED repos: {not_started}")

        # Close connection before cleanup
        conn.close()

        print("\nM12 ROOT CAUSE:")
        if result.stop_reason is None:
            print("  stop_reason is None (not 'TIME_LIMIT')")
            print(
                "  -> Time limit check doesn't set stop_reason, or sets on wrong object, or overwritten"
            )
        elif result.stop_reason != "TIME_LIMIT":
            print(f"  stop_reason is '{result.stop_reason}' (not 'TIME_LIMIT')")


if __name__ == "__main__":
    run_m10_scenario()
    run_m11_scenario()
    run_m12_scenario()
