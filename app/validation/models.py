"""Models for real-world validation framework."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class ReviewLabel(StrEnum):
    """Manual review classification labels.

    These labels represent human judgment about a finding.
    They do NOT indicate whether a credential is live/working.
    """

    LIKELY_REAL_SECRET = "likely_real_secret"
    LIKELY_FALSE_POSITIVE = "likely_false_positive"
    PLACEHOLDER = "placeholder"
    TEST_VALUE = "test_value"
    DOCUMENTATION = "documentation"
    RANDOM_IDENTIFIER = "random_identifier"
    UNKNOWN = "unknown"


@dataclass
class ValidationRepository:
    """Repository selected for validation."""

    owner: str
    """Repository owner"""

    repo: str
    """Repository name"""

    reason: str
    """Why this repository was selected"""

    language: str | None = None
    """Primary programming language"""

    authorized: bool = False
    """Whether user has authorization to access this repository"""

    expected_category: str | None = None
    """Optional expected finding category (not used for selection bias)"""

    notes: str | None = None
    """Additional notes about this repository"""


@dataclass
class ValidationBudget:
    """Resource limits for validation runs."""

    max_repositories: int | None = None
    """Maximum number of repositories to scan"""

    max_commits_per_repository: int = 100
    """Maximum commits to scan per repository"""

    max_files_per_commit: int = 100
    """Maximum files to process per commit"""

    max_file_size: int = 1_000_000
    """Maximum file size in bytes"""

    max_total_requests: int | None = None
    """Maximum total GitHub API requests"""

    max_runtime_per_repository: int | None = None
    """Maximum runtime per repository in seconds"""


@dataclass
class FindingSummary:
    """Summary of a single finding (no raw credential values).

    This is safe to store for third-party repositories.
    """

    repository: str
    """Repository in owner/repo format"""

    commit_sha: str
    """Commit SHA where finding was discovered"""

    commit_timestamp: datetime
    """Commit timestamp"""

    file_path: str
    """File path"""

    line_start: int | None
    """Starting line number"""

    line_end: int | None
    """Ending line number"""

    provider: str | None
    """Detected provider (e.g., 'aws', 'github')"""

    secret_type: str | None
    """Detected secret type (e.g., 'access_key', 'token')"""

    score: float
    """Detection score"""

    level: str
    """Risk level (HIGH, MEDIUM, LOW)"""

    positive_evidence: list[str] = field(default_factory=list)
    """Structural evidence (no raw values)"""

    discovery_method: str = "patch"
    """How the finding was discovered"""


@dataclass
class ValidationResult:
    """Result of scanning a single repository."""

    repository: str
    """Repository in owner/repo format"""

    validation_run_id: str
    """Validation run identifier"""

    scan_status: str
    """Scan status (COMPLETED, PARTIAL, FAILED)"""

    scan_window_since: datetime | None = None
    """Scan window start"""

    scan_window_until: datetime | None = None
    """Scan window end"""

    started_at: datetime = field(default_factory=datetime.now)
    """Scan start time"""

    finished_at: datetime | None = None
    """Scan finish time"""

    # Statistics
    commits_discovered: int = 0
    commits_processed: int = 0
    commits_skipped: int = 0

    files_seen: int = 0
    files_scanned: int = 0
    files_skipped: int = 0

    patches_available: int = 0
    patches_missing: int = 0

    full_file_escalations: int = 0
    full_file_skipped: int = 0

    candidates_extracted: int = 0
    candidates_rejected: int = 0
    candidates_scored: int = 0

    high_findings: int = 0
    medium_findings: int = 0
    low_findings: int = 0

    errors: dict[str, int] = field(default_factory=dict)
    """Error counts by category"""

    duration_seconds: float | None = None
    """Total scan duration"""

    # Finding summaries (safe to store)
    findings: list[FindingSummary] = field(default_factory=list)
    """Summary of findings (no raw credential values)"""

    # Version tracking
    detector_version: str = "v0.7"
    """Detector version used"""

    scorer_version: str = "rules-v1"
    """Scorer version used"""


@dataclass
class ValidationRun:
    """Metadata for a complete validation run."""

    run_id: str
    """Unique run identifier (e.g., 'validation-run-2026-09-23-01')"""

    started_at: datetime
    """Run start time"""

    finished_at: datetime | None = None
    """Run finish time"""

    repository_count: int = 0
    """Number of repositories in run"""

    completed_count: int = 0
    """Number of completed scans"""

    partial_count: int = 0
    """Number of partial scans"""

    failed_count: int = 0
    """Number of failed scans"""

    total_requests: int = 0
    """Total GitHub API requests made"""

    rate_limit_events: int = 0
    """Number of rate limit events encountered"""

    budget: ValidationBudget = field(default_factory=ValidationBudget)
    """Resource budget for this run"""

    scanner_version: str = "v1.2"
    """Scanner version"""

    detector_version: str = "v0.7"
    """Detector version"""

    scorer_version: str = "rules-v1"
    """Scorer version"""

    github_client_version: str = "v1.1"
    """GitHub API client version"""


@dataclass
class ReviewedFinding:
    """A finding that has been manually reviewed."""

    review_id: str
    """Unique review identifier"""

    repository: str
    """Repository in owner/repo format"""

    commit_sha: str
    """Commit SHA"""

    file_path: str
    """File path"""

    line_start: int | None
    """Starting line number"""

    provider: str | None
    """Detected provider"""

    secret_type: str | None
    """Detected secret type"""

    score: float
    """Detection score"""

    level: str
    """Original risk level"""

    review_label: ReviewLabel
    """Manual review classification"""

    review_reason: str
    """Explanation for review decision"""

    reviewer: str
    """Reviewer identifier"""

    reviewed_at: datetime = field(default_factory=datetime.now)
    """Review timestamp"""
