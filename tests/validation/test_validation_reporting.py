"""Tests for validation reporting logic."""

from datetime import datetime

from app.validation import (
    ValidationBudget,
    ValidationRepository,
    ValidationResult,
    ValidationRun,
    aggregate_candidates,
    aggregate_commits,
    aggregate_errors,
    aggregate_file_types,
    aggregate_provider_distribution,
    aggregate_repository_counts,
    aggregate_score_distribution,
)


def test_repository_counts_calculated():
    """Test that repository counts are calculated correctly."""
    run = ValidationRun(
        run_id="test-run",
        started_at=datetime.now(),
        repository_count=10,
    )

    # Simulate scan completion
    run.completed_count = 7
    run.partial_count = 2
    run.failed_count = 1

    counts = aggregate_repository_counts(run)

    assert counts["total"] == 10
    assert counts["completed"] == 7
    assert counts["partial"] == 2
    assert counts["failed"] == 1
    assert counts["completed"] + counts["partial"] + counts["failed"] == counts["total"]


def test_aggregate_commit_counts():
    """Test aggregation of commit counts across repositories."""
    results = [
        ValidationResult(
            repository="repo-1",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            commits_processed=10,
        ),
        ValidationResult(
            repository="repo-2",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            commits_processed=20,
        ),
        ValidationResult(
            repository="repo-3",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            commits_processed=15,
        ),
    ]

    total_commits = aggregate_commits(results)
    assert total_commits == 45


def test_aggregate_candidate_counts():
    """Test aggregation of candidate counts."""
    results = [
        ValidationResult(
            repository="repo-1",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            candidates_extracted=25,
        ),
        ValidationResult(
            repository="repo-2",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            candidates_extracted=30,
        ),
        ValidationResult(
            repository="repo-3",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            candidates_extracted=20,
        ),
    ]

    total_candidates = aggregate_candidates(results)
    assert total_candidates == 75


def test_score_distribution_aggregation():
    """Test aggregation of score distribution."""
    results = [
        ValidationResult(
            repository="repo-1",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            high_findings=2,
            medium_findings=5,
            low_findings=10,
        ),
        ValidationResult(
            repository="repo-2",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            high_findings=3,
            medium_findings=7,
            low_findings=15,
        ),
        ValidationResult(
            repository="repo-3",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            high_findings=1,
            medium_findings=4,
            low_findings=8,
        ),
    ]

    distribution = aggregate_score_distribution(results)

    assert distribution["HIGH"] == 6
    assert distribution["MEDIUM"] == 16
    assert distribution["LOW"] == 33


def test_provider_distribution():
    """Test provider distribution tracking."""
    from app.validation.models import FindingSummary

    findings = [
        FindingSummary(
            repository="repo-1",
            commit_sha="abc",
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=1,
            line_end=1,
            provider="aws",
            secret_type="access_key",
            score=80,
            level="HIGH",
        ),
        FindingSummary(
            repository="repo-1",
            commit_sha="def",
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=2,
            line_end=2,
            provider="aws",
            secret_type="secret_key",
            score=75,
            level="MEDIUM",
        ),
        FindingSummary(
            repository="repo-2",
            commit_sha="ghi",
            commit_timestamp=datetime.now(),
            file_path="app.js",
            line_start=10,
            line_end=10,
            provider="github",
            secret_type="token",
            score=85,
            level="HIGH",
        ),
    ]

    provider_counts = aggregate_provider_distribution(findings)

    assert provider_counts["aws"] == 2
    assert provider_counts["github"] == 1


def test_language_distribution():
    """Test language-based aggregation."""
    repositories = [
        ValidationRepository(owner="org", repo="repo1", reason="test", language="Python"),
        ValidationRepository(owner="org", repo="repo2", reason="test", language="Python"),
        ValidationRepository(owner="org", repo="repo3", reason="test", language="JavaScript"),
        ValidationRepository(owner="org", repo="repo4", reason="test", language="Go"),
        ValidationRepository(owner="org", repo="repo5", reason="test", language="Python"),
    ]

    # Count by language
    language_counts = {}
    for repo in repositories:
        lang = repo.language or "unknown"
        language_counts[lang] = language_counts.get(lang, 0) + 1

    assert language_counts["Python"] == 3
    assert language_counts["JavaScript"] == 1
    assert language_counts["Go"] == 1


def test_file_type_aggregation():
    """Test file type aggregation from findings."""
    from app.validation.models import FindingSummary

    findings = [
        FindingSummary(
            repository="repo-1",
            commit_sha="abc",
            commit_timestamp=datetime.now(),
            file_path="config.py",
            line_start=1,
            line_end=1,
            provider="aws",
            secret_type="key",
            score=80,
            level="HIGH",
        ),
        FindingSummary(
            repository="repo-1",
            commit_sha="def",
            commit_timestamp=datetime.now(),
            file_path="settings.json",
            line_start=2,
            line_end=2,
            provider="aws",
            secret_type="key",
            score=75,
            level="MEDIUM",
        ),
        FindingSummary(
            repository="repo-2",
            commit_sha="ghi",
            commit_timestamp=datetime.now(),
            file_path="config.yaml",
            line_start=10,
            line_end=10,
            provider="github",
            secret_type="token",
            score=85,
            level="HIGH",
        ),
    ]

    file_type_counts = aggregate_file_types(findings)

    assert file_type_counts["py"] == 1
    assert file_type_counts["json"] == 1
    assert file_type_counts["yaml"] == 1


def test_failure_count_aggregation():
    """Test failure category aggregation."""
    results = [
        ValidationResult(
            repository="repo-1",
            validation_run_id="test-run",
            scan_status="PARTIAL",
            errors={"RATE_LIMIT": 1, "FILE_TOO_LARGE": 2},
        ),
        ValidationResult(
            repository="repo-2",
            validation_run_id="test-run",
            scan_status="PARTIAL",
            errors={"MISSING_PATCH": 5, "FILE_TOO_LARGE": 1},
        ),
        ValidationResult(
            repository="repo-3",
            validation_run_id="test-run",
            scan_status="COMPLETED",
            errors={},
        ),
    ]

    total_errors = aggregate_errors(results)

    assert total_errors["RATE_LIMIT"] == 1
    assert total_errors["FILE_TOO_LARGE"] == 3
    assert total_errors["MISSING_PATCH"] == 5


def test_validation_run_duration():
    """Test validation run duration calculation."""
    run = ValidationRun(
        run_id="test-run",
        started_at=datetime(2026, 9, 23, 12, 0, 0),
        repository_count=5,
    )

    run.finished_at = datetime(2026, 9, 23, 13, 30, 0)
    duration = (run.finished_at - run.started_at).total_seconds()

    assert duration == 5400.0  # 90 minutes


def test_rate_limit_tracking():
    """Test rate limit event tracking."""
    run = ValidationRun(
        run_id="test-run",
        started_at=datetime.now(),
        repository_count=10,
    )

    # Simulate rate limit events
    run.rate_limit_events = 3
    run.total_requests = 1500

    assert run.rate_limit_events == 3
    assert run.total_requests == 1500


def test_budget_tracking():
    """Test that budget is tracked in run metadata."""
    budget = ValidationBudget(
        max_repositories=50,
        max_commits_per_repository=100,
        max_files_per_commit=50,
        max_file_size=1_000_000,
        max_total_requests=5000,
    )

    run = ValidationRun(
        run_id="test-run",
        started_at=datetime.now(),
        repository_count=50,
        budget=budget,
    )

    assert run.budget.max_repositories == 50
    assert run.budget.max_commits_per_repository == 100
    assert run.budget.max_total_requests == 5000


def test_version_consistency_across_results():
    """Test that detector versions are consistent across results."""
    results = [
        ValidationResult(
            repository="repo-1",
            validation_run_id="test-run",
            scan_status="COMPLETED",
        ),
        ValidationResult(
            repository="repo-2",
            validation_run_id="test-run",
            scan_status="COMPLETED",
        ),
        ValidationResult(
            repository="repo-3",
            validation_run_id="test-run",
            scan_status="COMPLETED",
        ),
    ]

    # All results should have same versions
    detector_versions = {r.detector_version for r in results}
    scorer_versions = {r.scorer_version for r in results}

    assert len(detector_versions) == 1
    assert len(scorer_versions) == 1
    assert "v0.7" in detector_versions
    assert "rules-v1" in scorer_versions
