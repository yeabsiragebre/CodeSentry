#!/usr/bin/env python3
"""Mock run demo - two runs showing rerun behavior."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store
from tests.support.mock_github import MockGitHub, make_secret_patch


def main():
    mock = MockGitHub(seed=999)
    now = datetime(2026, 10, 31, 12, 0, 0, tzinfo=UTC)

    # Add 2 repos with canaries
    mock.add_repo("demo/repo1", 9001, (now - timedelta(hours=1)).isoformat())
    patch1, canary1 = make_secret_patch(mock.rng, "github_token")
    mock.add_commit(
        "demo/repo1", (now - timedelta(hours=1)).isoformat(), [("config.py", "added", patch1)]
    )

    mock.add_repo("demo/repo2", 9002, (now - timedelta(hours=2)).isoformat())
    patch2, canary2 = make_secret_patch(mock.rng, "aws_key")
    mock.add_commit(
        "demo/repo2", (now - timedelta(hours=2)).isoformat(), [("secret.py", "added", patch2)]
    )

    # Store canaries for checking
    canaries = [c for c in [canary1, canary2] if c]

    # Run 1
    config = Config(
        hours=24,
        interval_hours=None,
        max_repos=2,
        max_commits_per_repo=10,
        max_requests=100,
        max_search_requests=10,
        rate_limit_reserve=0,
        max_seconds=1800,
        slice_minutes=120,
        sampling="newest",
        language=None,
        min_size_kb=None,
        max_size_kb=None,
        db=":memory:",
        out="/tmp/demo_out",
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    budget1 = RequestBudget(max_requests=100)
    client1 = GitHubClient(token="demo_token", transport=mock.transport, budget=budget1)
    conn = connect(":memory:")
    migrate(conn)
    store = Store(conn, clock=lambda: now)

    result1 = run_scan_recent(
        config,
        client=client1,
        store=store,
        clock=lambda: now,
        monotonic=lambda: 0.0,
        sleep=lambda s: None,
        out_dir="/tmp/demo_out",
    )

    # Run 2 (rerun)
    budget2 = RequestBudget(max_requests=100)
    client2 = GitHubClient(token="demo_token", transport=mock.transport, budget=budget2)

    result2 = run_scan_recent(
        config,
        client=client2,
        store=store,
        clock=lambda: now,
        monotonic=lambda: 0.0,
        sleep=lambda s: None,
        out_dir="/tmp/demo_out",
    )

    conn.close()

    # Check canary hits
    canary_hits = 0
    for canary in canaries:
        if canary in str(result1) or canary in str(result2):
            canary_hits += 1

    # Print JSON summary
    summary = {
        "run1": {
            "status": result1.status,
            "repos": len(result1.repos),
            "commits": sum(r.commits_scanned for r in result1.repos),
            "findings": sum(r.findings for r in result1.repos),
        },
        "run2": {
            "status": result2.status,
            "repos": len(result2.repos),
            "commits": sum(r.commits_scanned for r in result2.repos),
            "findings": sum(r.findings for r in result2.repos),
        },
        "budget_sent": budget1.requests_sent + budget2.requests_sent,
        "transport_scan": mock.count,
        "mock_count": mock.count,
        "canary_hits": canary_hits,
    }

    print(json.dumps(summary, indent=2))

    # Assertions
    assert result2.repos[0].commits_scanned == 0, "Run2 should process 0 commits"
    assert sum(r.findings for r in result1.repos) > 0, "Run1 should have findings"
    assert budget1.requests_sent + budget2.requests_sent == mock.count, "Budget mismatch"
    assert canary_hits == 0, "Canaries leaked"


if __name__ == "__main__":
    main()
