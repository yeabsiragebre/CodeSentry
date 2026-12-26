"""Scanner models for repository scanning.

Defines scan configuration, run state, findings, and statistics.
"""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class ScanStatus(StrEnum):
    """Scan execution status."""

    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    NOT_STARTED = "not_started"
    BUDGET_EXHAUSTED = "budget_exhausted"


class FailureCategory(StrEnum):
    """Categories of scan failures."""

    API_ERROR = "api_error"
    RATE_LIMIT = "rate_limit"
    BUDGET_EXHAUSTED = "budget_exhausted"
    MISSING_PATCH = "missing_patch"
    FILE_TOO_LARGE = "file_too_large"
    BINARY_FILE = "binary_file"
    INVALID_DIFF = "invalid_diff"
    PERMISSION = "permission"
    UNEXPECTED_ERROR = "unexpected_error"


class ScanConfig(BaseModel):
    """Configuration for a repository scan."""

    owner: str = Field(description="Repository owner")
    repo: str = Field(description="Repository name")
    ref: str | None = Field(default=None, description="Git reference (branch/tag/SHA)")
    since: str | None = Field(
        default=None, description="ISO 8601 timestamp - scan commits after this date"
    )
    until: str | None = Field(
        default=None, description="ISO 8601 timestamp - scan commits before this date"
    )
    max_commits: int = Field(default=100, description="Maximum commits to scan")
    max_files_per_commit: int = Field(
        default=100, description="Maximum files to process per commit"
    )
    max_file_size: int = Field(
        default=1_000_000, description="Maximum file size in bytes (1MB default)"
    )
    include_deleted: bool = Field(default=False, description="Whether to scan deleted file content")


class ScanRun(BaseModel):
    """State of a repository scan execution."""

    scan_id: str = Field(default_factory=lambda: str(uuid4()), description="Unique scan ID")
    repository: str = Field(description="Repository full name (owner/repo)")
    started_at: datetime = Field(default_factory=datetime.now, description="Scan start timestamp")
    finished_at: datetime | None = Field(default=None, description="Scan completion timestamp")
    config: ScanConfig = Field(description="Scan configuration")
    status: ScanStatus = Field(default=ScanStatus.RUNNING, description="Current scan status")


class ScanFinding(BaseModel):
    """A potential secret detected during scanning.

    Contains NO raw credential values - only metadata and structural evidence.
    """

    repository: str = Field(description="Repository full name (owner/repo)")
    commit_sha: str = Field(description="Commit SHA where secret was found")
    commit_timestamp: datetime = Field(description="Commit timestamp")
    file_path: str = Field(description="File path in repository")
    previous_file_path: str | None = Field(
        default=None, description="Previous path if file was renamed"
    )
    line_start: int | None = Field(default=None, description="Starting line number in file")
    line_end: int | None = Field(default=None, description="Ending line number in file")

    # Detection metadata
    provider: str | None = Field(default=None, description="Detected provider (e.g., AWS)")
    secret_type: str | None = Field(default=None, description="Type of secret (e.g., access_key)")
    score: float = Field(description="Detection score (0-100)")
    level: str = Field(description="Risk level (LOW, MEDIUM, HIGH)")

    # Structural evidence (no raw values)
    positive_evidence: list[str] = Field(
        default_factory=list,
        description="Structural evidence supporting detection (no value excerpts)",
    )
    negative_evidence: list[str] = Field(
        default_factory=list,
        description="Evidence against detection (no value excerpts)",
    )

    # Metadata
    detector_version: str = Field(
        default="V0", description="Detector version that produced this finding"
    )
    scorer_version: str = Field(
        default="V0.6", description="Scorer version that produced this finding"
    )
    discovery_method: str = Field(description="How secret was discovered (patch, full_file)")


class ScanStatistics(BaseModel):
    """Statistics from a repository scan."""

    # Commit statistics
    commits_discovered: int = Field(default=0, description="Total commits discovered")
    commits_processed: int = Field(default=0, description="Commits processed successfully")
    commits_skipped: int = Field(default=0, description="Commits skipped")

    # File statistics
    files_seen: int = Field(default=0, description="Total changed files seen")
    files_scanned: int = Field(default=0, description="Files actually scanned")
    files_skipped: int = Field(default=0, description="Files skipped")

    # Patch statistics
    patches_available: int = Field(default=0, description="Files with patches available")
    patches_missing: int = Field(default=0, description="Files missing patches")

    # Escalation statistics
    full_file_escalations: int = Field(default=0, description="Full file retrievals performed")
    full_file_skipped: int = Field(
        default=0, description="Full file retrievals skipped (too large)"
    )

    # Candidate statistics
    candidates_extracted: int = Field(default=0, description="Candidates extracted")
    candidates_rejected: int = Field(default=0, description="Candidates rejected by filter")
    candidates_scored: int = Field(default=0, description="Candidates scored")

    # Finding statistics
    high_findings: int = Field(default=0, description="HIGH risk findings")
    medium_findings: int = Field(default=0, description="MEDIUM risk findings")
    low_findings: int = Field(default=0, description="LOW risk findings")

    # Error tracking
    errors: dict[str, int] = Field(default_factory=dict, description="Error counts by category")

    def record_error(self, category: FailureCategory):
        """Record an error by category."""
        cat_str = category.value
        self.errors[cat_str] = self.errors.get(cat_str, 0) + 1
