"""Aggregation functions for validation results.

Provides utilities for aggregating statistics across multiple validation results.
"""

from collections import Counter

from app.validation.models import FindingSummary, ValidationResult, ValidationRun


def aggregate_repository_counts(run: ValidationRun) -> dict[str, int]:
    """Calculate repository status counts.

    Args:
        run: ValidationRun with status counts

    Returns:
        Dict with total, completed, partial, failed counts
    """
    return {
        "total": run.repository_count,
        "completed": run.completed_count,
        "partial": run.partial_count,
        "failed": run.failed_count,
    }


def aggregate_commits(results: list[ValidationResult]) -> int:
    """Sum commits processed across all results.

    Args:
        results: List of ValidationResult objects

    Returns:
        Total commits processed
    """
    return sum(r.commits_processed for r in results)


def aggregate_candidates(results: list[ValidationResult]) -> int:
    """Sum candidates extracted across all results.

    Args:
        results: List of ValidationResult objects

    Returns:
        Total candidates extracted
    """
    return sum(r.candidates_extracted for r in results)


def aggregate_score_distribution(results: list[ValidationResult]) -> dict[str, int]:
    """Aggregate finding counts by score level.

    Args:
        results: List of ValidationResult objects

    Returns:
        Dict with HIGH, MEDIUM, LOW counts
    """
    return {
        "HIGH": sum(r.high_findings for r in results),
        "MEDIUM": sum(r.medium_findings for r in results),
        "LOW": sum(r.low_findings for r in results),
    }


def aggregate_provider_distribution(findings: list[FindingSummary]) -> dict[str, int]:
    """Count findings by provider.

    Args:
        findings: List of FindingSummary objects

    Returns:
        Dict mapping provider name to count
    """
    provider_counts = Counter()
    for finding in findings:
        provider = finding.provider or "unknown"
        provider_counts[provider] += 1
    return dict(provider_counts)


def aggregate_file_types(findings: list[FindingSummary]) -> dict[str, int]:
    """Count findings by file extension.

    Args:
        findings: List of FindingSummary objects

    Returns:
        Dict mapping file extension to count
    """
    file_type_counts = Counter()
    for finding in findings:
        ext = finding.file_path.split(".")[-1] if "." in finding.file_path else "no_ext"
        file_type_counts[ext] += 1
    return dict(file_type_counts)


def aggregate_errors(results: list[ValidationResult]) -> dict[str, int]:
    """Aggregate error counts across all results.

    Args:
        results: List of ValidationResult objects

    Returns:
        Dict mapping error category to total count
    """
    total_errors = Counter()
    for result in results:
        for category, count in result.errors.items():
            total_errors[category] += count
    return dict(total_errors)


def aggregate_files_scanned(results: list[ValidationResult]) -> int:
    """Sum files scanned across all results.

    Args:
        results: List of ValidationResult objects

    Returns:
        Total files scanned
    """
    return sum(r.files_scanned for r in results)


def aggregate_total_findings(results: list[ValidationResult]) -> int:
    """Sum all findings across all results.

    Args:
        results: List of ValidationResult objects

    Returns:
        Total findings (HIGH + MEDIUM + LOW)
    """
    return sum(r.high_findings + r.medium_findings + r.low_findings for r in results)
