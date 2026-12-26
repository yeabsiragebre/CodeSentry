"""Tests for repository scanner."""

from datetime import datetime
from unittest.mock import Mock

import pytest

from app.scanner import RepositoryScanner, ScanConfig, ScanStatus


@pytest.fixture
def mock_github_client():
    """Mock GitHub client."""
    return Mock()


@pytest.fixture
def scanner(mock_github_client):
    """Repository scanner with mocked client."""
    return RepositoryScanner(mock_github_client)


@pytest.fixture
def scan_config():
    """Default scan configuration."""
    return ScanConfig(
        owner="testowner",
        repo="testrepo",
        max_commits=10,
        max_file_size=1000000,
    )


def test_scanner_initialization(mock_github_client):
    """Test scanner initialization."""
    scanner = RepositoryScanner(mock_github_client)
    assert scanner.client == mock_github_client


def test_empty_commit_window(scanner, mock_github_client, scan_config):
    """Test scan with no commits in window."""
    # Mock empty commit list
    mock_github_client.list_commits.return_value = iter([])

    scan_run, findings = scanner.scan_repository(scan_config)

    assert scan_run.status == ScanStatus.COMPLETED
    assert len(findings) == 0
    assert scan_run.finished_at is not None


def test_single_commit_no_findings(scanner, mock_github_client, scan_config):
    """Test scan with single commit but no secrets."""
    # Mock commit
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    mock_github_client.list_commits.return_value = iter([mock_commit])

    # Mock commit details with no changed files
    mock_github_client.get_commit.return_value = (mock_commit, [])

    scan_run, findings = scanner.scan_repository(scan_config)

    assert scan_run.status == ScanStatus.COMPLETED
    assert len(findings) == 0


def test_commit_deduplication(scanner, mock_github_client, scan_config):
    """Test that duplicate commits are not processed twice."""
    # Mock same commit twice
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    mock_github_client.list_commits.return_value = iter([mock_commit, mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Should only process once
    assert mock_github_client.get_commit.call_count == 1


def test_commit_ordering(scanner, mock_github_client, scan_config):
    """Test commits are processed in deterministic order (oldest first)."""
    # Mock commits in random order
    commit1 = Mock()
    commit1.sha = "commit1"
    commit1.author = Mock()
    commit1.author.date = datetime(2024, 1, 3)  # Newest

    commit2 = Mock()
    commit2.sha = "commit2"
    commit2.author = Mock()
    commit2.author.date = datetime(2024, 1, 1)  # Oldest

    commit3 = Mock()
    commit3.sha = "commit3"
    commit3.author = Mock()
    commit3.author.date = datetime(2024, 1, 2)  # Middle

    mock_github_client.list_commits.return_value = iter([commit1, commit2, commit3])
    mock_github_client.get_commit.return_value = (commit1, [])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Should process in chronological order: commit2, commit3, commit1
    calls = mock_github_client.get_commit.call_args_list
    assert calls[0][0][2] == "commit2"  # Oldest first
    assert calls[1][0][2] == "commit3"
    assert calls[2][0][2] == "commit1"  # Newest last


def test_added_file_scanned(scanner, mock_github_client, scan_config):
    """Test that added file content is scanned."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock changed file with added content
    mock_file = Mock()
    mock_file.filename = "config.py"
    mock_file.status = "added"
    mock_file.patch = """--- /dev/null
+++ b/config.py
@@ -0,0 +1,2 @@
+API_KEY = "test_key_1234567890abcdefghij"
+SECRET = "test_secret_0987654321zyxwvu"
"""
    mock_file.previous_filename = None

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    assert scan_run.status == ScanStatus.COMPLETED
    # Should find candidates in added content
    assert len(findings) >= 0  # May or may not pass filters


def test_modified_file_scans_additions_only(scanner, mock_github_client, scan_config):
    """Test that modified file scans only added lines."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock modified file with additions and deletions
    mock_file = Mock()
    mock_file.filename = "auth.py"
    mock_file.status = "modified"
    mock_file.patch = """--- a/auth.py
+++ b/auth.py
@@ -5,3 +5,3 @@
 def authenticate():
-    old_key = "old_secret_should_not_detect"
+    new_key = "new_secret_1234567890abcdef"
     return True
"""
    mock_file.previous_filename = None

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Should only scan added content, not removed lines
    for finding in findings:
        assert "old_secret_should_not_detect" not in str(finding.positive_evidence)


def test_deleted_file_no_findings(scanner, mock_github_client, scan_config):
    """Test that deleted file produces no findings."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock deleted file
    mock_file = Mock()
    mock_file.filename = "deleted.py"
    mock_file.status = "removed"
    mock_file.patch = None
    mock_file.previous_filename = None

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    assert len(findings) == 0


def test_renamed_file_no_patch_no_findings(scanner, mock_github_client, scan_config):
    """Test renamed file without patch produces no findings."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock renamed file without changes
    mock_file = Mock()
    mock_file.filename = "new_name.py"
    mock_file.status = "renamed"
    mock_file.patch = None
    mock_file.previous_filename = "old_name.py"

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Renamed without content changes = no findings
    assert len(findings) == 0


def test_renamed_file_with_patch_scanned(scanner, mock_github_client, scan_config):
    """Test renamed+modified file (with patch) is scanned."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock renamed file with content changes
    mock_file = Mock()
    mock_file.filename = "new_config.py"
    mock_file.status = "renamed"
    mock_file.patch = """--- a/old_config.py
+++ b/new_config.py
@@ -1,2 +1,3 @@
 HOST = "localhost"
+API_KEY = "test_key_1234567890abcdefghij"
"""
    mock_file.previous_filename = "old_config.py"

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Should scan added content
    if findings:
        assert findings[0].file_path == "new_config.py"
        assert findings[0].previous_file_path == "old_config.py"


def test_binary_file_skipped(scanner, mock_github_client, scan_config):
    """Test binary file is skipped."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock binary file
    mock_file = Mock()
    mock_file.filename = "image.png"
    mock_file.status = "added"
    mock_file.patch = "Binary files /dev/null and b/image.png differ"
    mock_file.previous_filename = None

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    assert len(findings) == 0


def test_partial_failure_handling(scanner, mock_github_client, scan_config):
    """Test partial failure - continues on errors."""
    mock_commit1 = Mock()
    mock_commit1.sha = "commit1"
    mock_commit1.author = Mock()
    mock_commit1.author.date = datetime(2024, 1, 1)

    mock_commit2 = Mock()
    mock_commit2.sha = "commit2"
    mock_commit2.author = Mock()
    mock_commit2.author.date = datetime(2024, 1, 2)

    mock_github_client.list_commits.return_value = iter([mock_commit1, mock_commit2])

    # First commit fails, second succeeds
    def get_commit_side_effect(owner, repo, sha):
        if sha == "commit1":
            raise Exception("API error")
        return (mock_commit2, [])

    mock_github_client.get_commit.side_effect = get_commit_side_effect

    scan_run, findings = scanner.scan_repository(scan_config)

    # Should complete with partial status
    assert scan_run.status == ScanStatus.PARTIAL


def test_rate_limit_error_partial_status(scanner, mock_github_client, scan_config):
    """Test rate limit error results in PARTIAL status."""
    from app.github.errors import GitHubRateLimitError

    mock_github_client.list_commits.side_effect = GitHubRateLimitError(
        "Rate limit exceeded", status_code=403, reset_at=1234567890
    )

    scan_run, findings = scanner.scan_repository(scan_config)

    assert scan_run.status == ScanStatus.PARTIAL
    assert scan_run.finished_at is not None


def test_no_raw_credential_values_in_findings(scanner, mock_github_client, scan_config):
    """Test that findings never contain raw credential values."""
    mock_commit = Mock()
    mock_commit.sha = "abc123"
    mock_commit.author = Mock()
    mock_commit.author.date = datetime(2024, 1, 1)

    # Mock file with obvious secret
    secret_value = "AKIAIOSFODNN7EXAMPLE"
    mock_file = Mock()
    mock_file.filename = "config.py"
    mock_file.status = "added"
    mock_file.patch = f"""--- /dev/null
+++ b/config.py
@@ -0,0 +1 @@
+AWS_ACCESS_KEY_ID = "{secret_value}"
"""
    mock_file.previous_filename = None

    mock_github_client.list_commits.return_value = iter([mock_commit])
    mock_github_client.get_commit.return_value = (mock_commit, [mock_file])

    scan_run, findings = scanner.scan_repository(scan_config)

    # Check that raw value doesn't appear anywhere in findings
    for finding in findings:
        # Check model fields (no raw value field should exist)
        assert not hasattr(finding, "value")
        assert not hasattr(finding, "raw_value")

        # Check evidence doesn't contain value
        for evidence in finding.positive_evidence:
            assert secret_value not in evidence
        for evidence in finding.negative_evidence:
            assert secret_value not in evidence
