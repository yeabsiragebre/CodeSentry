"""Tests for validation models."""

from datetime import datetime

from app.validation.models import (
    FindingSummary,
    ReviewedFinding,
    ReviewLabel,
    ValidationBudget,
    ValidationRepository,
    ValidationResult,
    ValidationRun,
)


def test_validation_repository_creation():
    """Test ValidationRepository model."""
    repo = ValidationRepository(
        owner="test-owner",
        repo="test-repo",
        reason="Test repository",
        language="Python",
        authorized=False,
    )

    assert repo.owner == "test-owner"
    assert repo.repo == "test-repo"
    assert repo.reason == "Test repository"
    assert repo.language == "Python"
    assert repo.authorized is False
    assert repo.expected_category is None
    assert repo.notes is None


def test_validation_budget_defaults():
    """Test ValidationBudget default values."""
    budget = ValidationBudget()

    assert budget.max_repositories is None
    assert budget.max_commits_per_repository == 100
    assert budget.max_files_per_commit == 100
    assert budget.max_file_size == 1_000_000
    assert budget.max_total_requests is None
    assert budget.max_runtime_per_repository is None


def test_validation_budget_custom():
    """Test ValidationBudget with custom values."""
    budget = ValidationBudget(
        max_repositories=10,
        max_commits_per_repository=50,
        max_total_requests=1000,
    )

    assert budget.max_repositories == 10
    assert budget.max_commits_per_repository == 50
    assert budget.max_total_requests == 1000


def test_finding_summary_no_raw_values():
    """Test FindingSummary does not store raw credential values."""
    summary = FindingSummary(
        repository="owner/repo",
        commit_sha="abc123",
        commit_timestamp=datetime.now(),
        file_path="config.py",
        line_start=10,
        line_end=10,
        provider="aws",
        secret_type="access_key",
        score=85.0,
        level="HIGH",
        positive_evidence=["Provider pattern: aws/access_key"],
        discovery_method="patch",
    )

    # Verify fields exist
    assert summary.repository == "owner/repo"
    assert summary.provider == "aws"
    assert summary.score == 85.0

    # Verify no raw value field exists
    assert not hasattr(summary, "raw_value")
    assert not hasattr(summary, "credential_value")
    assert not hasattr(summary, "secret_value")


def test_validation_result_initialization():
    """Test ValidationResult initialization."""
    result = ValidationResult(
        repository="owner/repo",
        validation_run_id="test-run-001",
        scan_status="COMPLETED",
    )

    assert result.repository == "owner/repo"
    assert result.validation_run_id == "test-run-001"
    assert result.scan_status == "COMPLETED"
    assert result.commits_discovered == 0
    assert result.candidates_extracted == 0
    assert len(result.findings) == 0
    assert result.detector_version == "v0.7"
    assert result.scorer_version == "rules-v1"


def test_validation_result_statistics():
    """Test ValidationResult statistics accumulation."""
    result = ValidationResult(
        repository="owner/repo",
        validation_run_id="test-run-001",
        scan_status="COMPLETED",
    )

    # Update statistics
    result.commits_processed = 10
    result.files_scanned = 50
    result.candidates_extracted = 25
    result.high_findings = 2
    result.medium_findings = 5
    result.low_findings = 18

    assert result.commits_processed == 10
    assert result.files_scanned == 50
    assert result.candidates_extracted == 25
    assert result.high_findings == 2
    assert result.medium_findings == 5
    assert result.low_findings == 18


def test_validation_run_metadata():
    """Test ValidationRun metadata."""
    run = ValidationRun(
        run_id="validation-run-2026-09-23-01",
        started_at=datetime.now(),
        repository_count=10,
    )

    assert run.run_id == "validation-run-2026-09-23-01"
    assert run.repository_count == 10
    assert run.completed_count == 0
    assert run.partial_count == 0
    assert run.failed_count == 0
    assert run.scanner_version == "v1.2"
    assert run.detector_version == "v0.7"
    assert run.scorer_version == "rules-v1"


def test_validation_run_count_updates():
    """Test ValidationRun count updates."""
    run = ValidationRun(
        run_id="test-run",
        started_at=datetime.now(),
        repository_count=5,
    )

    # Simulate scan results
    run.completed_count = 3
    run.partial_count = 1
    run.failed_count = 1

    assert run.completed_count == 3
    assert run.partial_count == 1
    assert run.failed_count == 1
    assert run.completed_count + run.partial_count + run.failed_count == run.repository_count


def test_review_label_values():
    """Test ReviewLabel enum values."""
    assert ReviewLabel.LIKELY_REAL_SECRET.value == "likely_real_secret"
    assert ReviewLabel.LIKELY_FALSE_POSITIVE.value == "likely_false_positive"
    assert ReviewLabel.PLACEHOLDER.value == "placeholder"
    assert ReviewLabel.TEST_VALUE.value == "test_value"
    assert ReviewLabel.DOCUMENTATION.value == "documentation"
    assert ReviewLabel.RANDOM_IDENTIFIER.value == "random_identifier"
    assert ReviewLabel.UNKNOWN.value == "unknown"


def test_review_label_no_live_validation():
    """Test ReviewLabel does not include live validation labels."""
    # These labels should NOT exist
    labels = [label.value for label in ReviewLabel]

    assert "valid" not in labels
    assert "live" not in labels
    assert "working" not in labels
    assert "active" not in labels


def test_reviewed_finding_creation():
    """Test ReviewedFinding model."""
    finding = ReviewedFinding(
        review_id="review-001",
        repository="owner/repo",
        commit_sha="abc123",
        file_path="config.py",
        line_start=10,
        provider="aws",
        secret_type="access_key",
        score=85.0,
        level="HIGH",
        review_label=ReviewLabel.LIKELY_REAL_SECRET,
        review_reason="Strong provider match with production context",
        reviewer="human-reviewer",
    )

    assert finding.review_id == "review-001"
    assert finding.repository == "owner/repo"
    assert finding.review_label == ReviewLabel.LIKELY_REAL_SECRET
    assert finding.review_reason == "Strong provider match with production context"
    assert finding.reviewer == "human-reviewer"


def test_validation_result_version_tracking():
    """Test that validation results track detector versions."""
    result = ValidationResult(
        repository="owner/repo",
        validation_run_id="test-run",
        scan_status="COMPLETED",
    )

    # Verify version tracking fields exist
    assert hasattr(result, "detector_version")
    assert hasattr(result, "scorer_version")
    assert result.detector_version == "v0.7"
    assert result.scorer_version == "rules-v1"


def test_validation_result_error_tracking():
    """Test ValidationResult error tracking."""
    result = ValidationResult(
        repository="owner/repo",
        validation_run_id="test-run",
        scan_status="PARTIAL",
    )

    # Simulate error tracking
    result.errors = {
        "RATE_LIMIT": 2,
        "FILE_TOO_LARGE": 5,
        "MISSING_PATCH": 10,
    }

    assert result.errors["RATE_LIMIT"] == 2
    assert result.errors["FILE_TOO_LARGE"] == 5
    assert result.errors["MISSING_PATCH"] == 10
    assert len(result.errors) == 3
