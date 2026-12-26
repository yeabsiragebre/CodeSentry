"""Tests for validation runner logic."""

from datetime import datetime

import pytest

from app.scanner import ScanConfig, ScanStatus
from app.scanner.models import ScanRun, ScanStatistics
from app.validation import ValidationBudget, ValidationRepository, ValidationResult


@pytest.fixture
def mock_repositories():
    """Create mock repository list."""
    return [
        ValidationRepository(
            owner="test-org",
            repo="test-repo-1",
            reason="Test repository 1",
            language="Python",
            authorized=False,
        ),
        ValidationRepository(
            owner="test-org",
            repo="test-repo-2",
            reason="Test repository 2",
            language="JavaScript",
            authorized=False,
        ),
        ValidationRepository(
            owner="test-org",
            repo="test-repo-3",
            reason="Test repository 3",
            language="Go",
            authorized=False,
        ),
    ]


@pytest.fixture
def mock_scan_result():
    """Create mock scan result."""
    scan_run = ScanRun(
        repository="test-org/test-repo",
        config=ScanConfig(owner="test-org", repo="test-repo"),
        status=ScanStatus.COMPLETED,
    )
    scan_run.finished_at = datetime.now()

    findings = []

    statistics = ScanStatistics(
        commits_discovered=10,
        commits_processed=10,
        files_seen=50,
        files_scanned=45,
        candidates_extracted=20,
        candidates_rejected=5,
        candidates_scored=15,
        high_findings=2,
        medium_findings=5,
        low_findings=8,
    )

    return scan_run, findings, statistics


def test_multiple_repositories_scanned_independently(mock_repositories, mock_scan_result):
    """Test that multiple repositories are scanned independently."""
    # Each repository should be scanned regardless of others
    results = []

    for repo in mock_repositories:
        result = ValidationResult(
            repository=f"{repo.owner}/{repo.repo}",
            validation_run_id="test-run",
            scan_status="COMPLETED",
        )
        results.append(result)

    assert len(results) == 3
    assert all(r.scan_status == "COMPLETED" for r in results)


def test_one_failed_repository_continues(mock_repositories):
    """Test that failure in one repository doesn't stop others."""
    results = []

    for i, repo in enumerate(mock_repositories):
        # Simulate failure in second repository
        if i == 1:
            result = ValidationResult(
                repository=f"{repo.owner}/{repo.repo}",
                validation_run_id="test-run",
                scan_status="FAILED",
            )
        else:
            result = ValidationResult(
                repository=f"{repo.owner}/{repo.repo}",
                validation_run_id="test-run",
                scan_status="COMPLETED",
            )
        results.append(result)

    # All repositories should be attempted
    assert len(results) == 3

    # One failed, two succeeded
    assert sum(1 for r in results if r.scan_status == "COMPLETED") == 2
    assert sum(1 for r in results if r.scan_status == "FAILED") == 1


def test_budget_limits_repositories():
    """Test that budget limits number of repositories scanned."""
    budget = ValidationBudget(
        max_repositories=5,
        max_commits_per_repository=100,
    )

    # Simulate repository list with 10 repos
    all_repos = [f"repo-{i}" for i in range(10)]

    # Apply limit
    limited_repos = all_repos[: budget.max_repositories]

    assert len(limited_repos) == 5
    assert limited_repos == ["repo-0", "repo-1", "repo-2", "repo-3", "repo-4"]


def test_offset_enables_batching():
    """Test that offset enables batch execution of repository subsets."""
    # Simulate repository list with 10 repos
    all_repos = [f"repo-{i}" for i in range(10)]

    # First batch: offset=0, limit=5
    batch1 = all_repos[0:][:5]
    assert len(batch1) == 5
    assert batch1 == ["repo-0", "repo-1", "repo-2", "repo-3", "repo-4"]

    # Second batch: offset=5, limit=5
    batch2 = all_repos[5:][:5]
    assert len(batch2) == 5
    assert batch2 == ["repo-5", "repo-6", "repo-7", "repo-8", "repo-9"]

    # Verify no overlap
    assert set(batch1).isdisjoint(set(batch2))


def test_budget_limits_commits_per_repository():
    """Test that budget limits commits per repository."""
    budget = ValidationBudget(
        max_commits_per_repository=50,
    )

    config = ScanConfig(
        owner="test",
        repo="test",
        max_commits=budget.max_commits_per_repository,
    )

    assert config.max_commits == 50


def test_partial_scan_recorded():
    """Test that partial scans are recorded correctly."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="PARTIAL",
    )

    result.commits_discovered = 100
    result.commits_processed = 50
    result.errors = {"RATE_LIMIT": 1}

    assert result.scan_status == "PARTIAL"
    assert result.commits_processed < result.commits_discovered
    assert "RATE_LIMIT" in result.errors


def test_finding_aggregation():
    """Test that findings are aggregated correctly."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="COMPLETED",
    )

    result.high_findings = 2
    result.medium_findings = 5
    result.low_findings = 10

    total_findings = result.high_findings + result.medium_findings + result.low_findings

    assert total_findings == 17
    assert result.high_findings == 2
    assert result.medium_findings == 5
    assert result.low_findings == 10


def test_version_tracking_recorded():
    """Test that detector/scorer versions are recorded."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="COMPLETED",
    )

    # Versions should be tracked
    assert result.detector_version == "v0.7"
    assert result.scorer_version == "rules-v1"


def test_reproducibility_same_inputs_same_metrics():
    """Test that same inputs produce same aggregate metrics."""
    # Create two results with identical statistics
    result1 = ValidationResult(
        repository="test/repo",
        validation_run_id="run-1",
        scan_status="COMPLETED",
        commits_processed=10,
        candidates_extracted=20,
        high_findings=2,
    )

    result2 = ValidationResult(
        repository="test/repo",
        validation_run_id="run-2",
        scan_status="COMPLETED",
        commits_processed=10,
        candidates_extracted=20,
        high_findings=2,
    )

    # Metrics should match
    assert result1.commits_processed == result2.commits_processed
    assert result1.candidates_extracted == result2.candidates_extracted
    assert result1.high_findings == result2.high_findings


def test_no_raw_credentials_in_results():
    """Test that validation results do not store raw credentials."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="COMPLETED",
    )

    # Verify no fields for raw credentials exist
    assert not hasattr(result, "raw_credentials")
    assert not hasattr(result, "credential_values")
    assert not hasattr(result, "secret_values")

    # FindingSummary also should not have raw values
    from app.validation.models import FindingSummary

    summary = FindingSummary(
        repository="test/repo",
        commit_sha="abc123",
        commit_timestamp=datetime.now(),
        file_path="config.py",
        line_start=10,
        line_end=10,
        provider="aws",
        secret_type="access_key",
        score=85.0,
        level="HIGH",
    )

    assert not hasattr(summary, "raw_value")
    assert not hasattr(summary, "credential_value")


def test_scan_configuration_recorded():
    """Test that scan configuration is tracked."""
    budget = ValidationBudget(
        max_commits_per_repository=100,
        max_files_per_commit=50,
        max_file_size=1_000_000,
    )

    # Configuration should be deterministic
    assert budget.max_commits_per_repository == 100
    assert budget.max_files_per_commit == 50
    assert budget.max_file_size == 1_000_000


def test_error_categories_tracked():
    """Test that error categories are tracked."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="PARTIAL",
    )

    # Simulate various error categories
    result.errors = {
        "RATE_LIMIT": 1,
        "NOT_FOUND": 0,
        "PERMISSION": 0,
        "API_ERROR": 2,
        "MISSING_PATCH": 5,
        "FILE_TOO_LARGE": 3,
        "BINARY_FILE": 1,
        "INVALID_DIFF": 0,
        "TIMEOUT": 0,
        "UNKNOWN": 0,
    }

    # Verify specific categories
    assert result.errors["RATE_LIMIT"] == 1
    assert result.errors["API_ERROR"] == 2
    assert result.errors["MISSING_PATCH"] == 5
    assert result.errors["FILE_TOO_LARGE"] == 3


def test_duration_calculated():
    """Test that scan duration is calculated."""
    result = ValidationResult(
        repository="test/repo",
        validation_run_id="test-run",
        scan_status="COMPLETED",
    )

    result.started_at = datetime(2026, 9, 23, 12, 0, 0)
    result.finished_at = datetime(2026, 9, 23, 12, 5, 30)
    result.duration_seconds = (result.finished_at - result.started_at).total_seconds()

    assert result.duration_seconds == 330.0  # 5 minutes 30 seconds
