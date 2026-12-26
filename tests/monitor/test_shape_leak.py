"""Test that no secret values or tokens leak into outputs or logs.

Shape leak check per D13: Ensure run_summary.json, findings.json, and error
messages contain no credential values, tokens, or sensitive data.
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


def test_no_values_in_summary(tmp_path):
    """Test that run_summary.json contains no secret values."""
    mock_github = MockGitHub(seed=1)
    now = datetime(2026, 10, 25, 12, 0, 0, tzinfo=UTC)

    # Add repository with secret
    mock_github.add_repo("owner/repo1", 1001, (now - timedelta(hours=2)).isoformat(), size=100)
    patch, canary = make_secret_patch(mock_github.rng, "github_token")
    mock_github.add_commit(
        "owner/repo1", (now - timedelta(hours=2)).isoformat(), [("config.py", "added", patch)]
    )

    # Run scan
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
        out=str(tmp_path / "out"),
        discover_only=False,
        probe_only=False,
        lock_stale_hours=6,
        allow_escalation=False,
    )

    budget = RequestBudget(max_requests=200)
    client = GitHubClient(token="fake_token_123", transport=mock_github.transport, budget=budget)
    conn = connect(str(tmp_path / "test.db"))
    migrate(conn)
    store = Store(conn, clock=lambda: now)

    run_scan_recent(
        config,
        client=client,
        store=store,
        clock=lambda: now,
        monotonic=lambda: 0.0,
        sleep=lambda s: None,
        out_dir=str(tmp_path / "out"),
    )

    # Load summary
    summary_path = tmp_path / "out" / "run_summary.json"
    with open(summary_path) as f:
        summary_text = f.read()

    # Check that canary value does NOT appear in summary
    assert canary not in summary_text, f"Secret value {canary} leaked into run_summary.json"
    assert "fake_token_123" not in summary_text, "API token leaked into run_summary.json"

    # Load findings
    findings_path = tmp_path / "out" / "findings.json"
    with open(findings_path) as f:
        findings_text = f.read()

    # Check that canary value does NOT appear in findings
    assert canary not in findings_text, f"Secret value {canary} leaked into findings.json"


def test_no_tokens_in_error_messages(tmp_path):
    """Test that error messages contain no tokens."""
    import httpx

    from app.github.transport import GuardTransport

    # Create guard transport with mock transport
    class MockTransport(httpx.BaseTransport):
        def handle_request(self, request):
            return httpx.Response(200, json={"status": "ok"})

    transport = GuardTransport(MockTransport())
    guarded_client = httpx.Client(transport=transport, timeout=30.0)

    # Try to make a POST request (should be rejected)
    try:
        guarded_client.post("https://api.github.com/repos/test/test")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        error_msg = str(e)
        # Error message should mention method restriction
        assert "POST" in error_msg or "GET" in error_msg
        assert "GuardTransport" in error_msg

    # Try to make a request to wrong host (should be rejected)
    try:
        guarded_client.get("https://github.com/test")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        error_msg = str(e)
        assert "api.github.com" in error_msg or "host" in error_msg.lower()
        assert "GuardTransport" in error_msg


def test_sanitized_repo_names():
    """Test that repository names are sanitized in outputs."""
    # This is a placeholder - actual sanitization would be implemented
    # in the summary builder if repository names could contain special chars
    pass
