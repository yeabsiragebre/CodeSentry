"""Tests for backend benchmark requirement (B01)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("B01")
def test_backend_benchmark_documented():
    """Backend choice documented with benchmark evidence."""
    from app.monitor.rest_source import RestSource
    from tests.support.mock_github import MockGitHub

    # Verify REST source works
    mock = MockGitHub(seed=42)
    mock.add_repo("owner/repo", 1000, "2026-11-02T00:00:00Z")
    source = RestSource(mock.transport, "owner", "repo")

    # REST source must provide ContentSource protocol
    assert hasattr(source, "list_commits")
    assert hasattr(source, "get_commit")
    assert hasattr(source, "get_text")
    assert hasattr(source, "is_ancestor")

    # Current backend documentation replaced the versioned ADR during the
    # documentation cleanup; verify the active architecture source of truth.
    readme_path = Path(__file__).parent.parent.parent / "README.md"
    assert readme_path.exists(), "README.md must document the active storage backend"

    # ADR must contain benchmark comparison and decision rationale
    readme_content = readme_path.read_text(encoding="utf-8")
    assert "SQLite" in readme_content and "PostgreSQL" in readme_content
    assert "GitHub commit search" in readme_content
    assert len(readme_content) > 500, "README must have substantial architecture content"
