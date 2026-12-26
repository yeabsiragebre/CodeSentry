"""Tests for runner bug fixes.

Tests for specific bugs found during review:
- Issue 2: Findings and summary consistency
- Issue 3: Output files on all exit paths
- Issue 4: Rate-limit and auth errors in commit loop
- Issue 5: Wrong status on search rate limit
- Issue 6: Timestamps in summary
"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.monitor.discovery import Config
from app.monitor.runner import RunResult, build_summary, run_scan_recent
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


def test_issue2_findings_and_summary_consistency(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Issue 2: Findings and findings_by_level must be consistent."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repository with findings at different levels
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)

    # Add multiple commits with secrets to generate findings
    for i in range(3):
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            "owner/repo1",
            (now - timedelta(hours=2, minutes=i)).isoformat(),
            [(f"config{i}.py", "added", patch)],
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

    # Run
    _result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(out_dir),
    )

    # Load summary
    summary_path = out_dir / "run_summary.json"
    with open(summary_path) as f:
        summary = json.load(f)

    # Load findings
    findings_path = out_dir / "findings.json"
    with open(findings_path) as f:
        findings_data = json.load(f)

    # Issue 2: findings should not be empty if there are findings in repos
    findings_total = summary["findings_total"]
    if findings_total > 0:
        # findings.json should have actual findings
        assert len(findings_data["findings"]) > 0, (
            "findings.json should not be empty when findings_total > 0"
        )

        # findings_by_level should sum to findings_total
        by_level_sum = sum(summary["findings_by_level"].values())
        assert by_level_sum == findings_total, (
            f"findings_by_level sum ({by_level_sum}) must equal findings_total ({findings_total})"
        )

        # Each finding should have metadata (no raw values)
        for finding in findings_data["findings"]:
            assert "repo_id" in finding
            assert "commit_sha" in finding
            assert "path" in finding
            assert "level" in finding
            # Should not contain raw credential values
            assert "value" not in finding or finding.get("value") is None

    conn.close()


def test_issue3_output_on_search_error(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Issue 3: Output files should be written even on SEARCH_ERROR."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    # Configure search to fail with 422
    mock_github.fail(r"/search/repositories", 422, times=1)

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

    # Run
    _result = run_scan_recent(
        test_config,
        client=client,
        store=store,
        clock=fake_clock,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        out_dir=str(out_dir),
    )

    # Issue 3: Output files should exist even on SEARCH_ERROR
    summary_path = out_dir / "run_summary.json"
    findings_path = out_dir / "findings.json"

    assert summary_path.exists(), "run_summary.json should exist even on SEARCH_ERROR"
    assert findings_path.exists(), "findings.json should exist even on SEARCH_ERROR"

    # Verify summary content
    with open(summary_path) as f:
        summary = json.load(f)

    assert summary["status"] == "FAILED"
    assert summary["stop_reason"] == "SEARCH_ERROR"

    conn.close()


def test_issue4_rate_limit_in_get_commit(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Issue 4: Rate limit errors in get_commit should propagate correctly."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repository with commit
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, _ = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
    )

    # Configure get_commit to fail with rate limit (403 with rate limit headers)
    mock_github.fail(
        r"/repos/.*/commits/[a-f0-9]+$",  # Individual commit endpoint
        403,
        headers={
            "x-ratelimit-resource": "core",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "1234567890",
        },
        times=1,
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

    # Issue 4: Rate limit in get_commit should set stop_reason to RATE_LIMIT, not continue processing
    assert result.stop_reason == "RATE_LIMIT", (
        f"Expected stop_reason RATE_LIMIT, got {result.stop_reason}"
    )
    assert result.status == "PARTIAL"

    conn.close()


def test_issue5_search_rate_limit_status(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Issue 5: Search rate limit should set status to PARTIAL, not COMPLETED."""
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_123")

    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repos in first slice only (to get them discovered)
    mock_github.add_repo("owner/repo0", 1000, (now - timedelta(hours=1)).isoformat(), size=100)

    # Configure search to fail with rate limit on second slice
    mock_github.fail(
        r"/search/repositories",
        403,
        headers={
            "x-ratelimit-resource": "search",
            "x-ratelimit-remaining": "0",
            "x-ratelimit-reset": "1234567890",
        },
        times=1,  # Fail once (will be the second search request)
    )

    # Setup
    db_path = tmp_path / "test.db"
    test_config.db = str(db_path)
    out_dir = tmp_path / "out"
    test_config.out = str(out_dir)
    test_config.max_repos = 10  # Try to get more repos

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
        out_dir=str(out_dir),
    )

    # Issue 5: Search rate limit should set status to PARTIAL
    assert result.stop_reason == "SEARCH_RATE_LIMIT"
    assert result.status == "PARTIAL", (
        f"Expected status PARTIAL for search rate limit, got {result.status}"
    )

    conn.close()


def test_issue6_timestamps_use_clock(tmp_path, fake_clock, fake_monotonic):
    """Issue 6: Timestamps should use injected clock, not datetime.now()."""

    # Create a result with known clock time
    clock_time = fake_clock()  # 2026-10-25 12:00:00 UTC

    result = RunResult(
        run_id=1,
        status="COMPLETED",
        stop_reason=None,
        window_start=clock_time.isoformat().replace("+00:00", "Z"),
        window_end=(clock_time + timedelta(hours=24)).isoformat().replace("+00:00", "Z"),
        window_hours=24,
        discovered=0,
        selected=0,
        started_at=clock_time.isoformat().replace("+00:00", "Z"),
        finished_at=(clock_time + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
    )

    # Build summary with empty findings
    summary = build_summary(result, "test_hash", "1.0", [])

    # Issue 6: Timestamps should match the clock time (2026-10-25)
    # Currently they use datetime.now() which would be 2026-10-26
    assert summary["started_at"].startswith("2026-10-25"), (
        f"started_at should use clock time (2026-10-25), got {summary['started_at']}"
    )
    assert summary["finished_at"].startswith("2026-10-25"), (
        f"finished_at should use clock time (2026-10-25), got {summary['finished_at']}"
    )
