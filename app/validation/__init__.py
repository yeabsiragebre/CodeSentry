"""Validation framework for real-world scanner evaluation.

This module provides models and utilities for controlled validation
of the scanner against real GitHub repositories.
"""

from .aggregation import (
    aggregate_candidates,
    aggregate_commits,
    aggregate_errors,
    aggregate_file_types,
    aggregate_files_scanned,
    aggregate_provider_distribution,
    aggregate_repository_counts,
    aggregate_score_distribution,
    aggregate_total_findings,
)
from .models import (
    FindingSummary,
    ReviewedFinding,
    ReviewLabel,
    ValidationBudget,
    ValidationRepository,
    ValidationResult,
    ValidationRun,
)

__all__ = [
    "ValidationRepository",
    "ValidationResult",
    "ValidationRun",
    "ValidationBudget",
    "FindingSummary",
    "ReviewLabel",
    "ReviewedFinding",
    "aggregate_repository_counts",
    "aggregate_commits",
    "aggregate_candidates",
    "aggregate_score_distribution",
    "aggregate_provider_distribution",
    "aggregate_file_types",
    "aggregate_errors",
    "aggregate_files_scanned",
    "aggregate_total_findings",
]
