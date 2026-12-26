"""Tests for runner summary output (Step 5e).

Tests build_summary and write_outputs per D14.
"""

import json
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


def test_summary_and_findings_output(
    tmp_path, mock_github, test_config, fake_clock, fake_monotonic, fake_sleep, monkeypatch
):
    """Test that run_summary.json and findings.json are created."""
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

    # Check output files exist
    summary_path = out_dir / "run_summary.json"
    findings_path = out_dir / "findings.json"

    assert summary_path.exists()
    assert findings_path.exists()

    # Load and check summary
    with open(summary_path) as f:
        summary = json.load(f)

    assert summary["schema"] == 1
    assert summary["run_id"] == result.run_id
    assert summary["status"] == "COMPLETED"
    assert summary["discovered"] == 1
    assert summary["selected"] == 1
    assert len(summary["repos"]) == 1
    assert summary["repos"][0]["full_name"] == "owner/repo1"
    assert "detector_hash" in summary
    assert "rule_version" in summary

    # Load findings
    with open(findings_path) as f:
        findings_data = json.load(f)

    assert "findings" in findings_data
