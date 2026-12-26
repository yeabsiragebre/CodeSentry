"""Verification models for credential status checking.

Defines credential status classifications, verification results, and associated
data structures for V5.3 commit-based credential verification.
"""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field


class CredentialStatus(StrEnum):
    """Provider-specific credential status classifications.

    These statuses represent the actual provider response, not assumptions.
    """

    ALIVE = "ALIVE"
    """Provider accepted the authentication request."""

    REVOKED = "REVOKED"
    """Provider explicitly confirms credential has been revoked."""

    RESTRICTED = "RESTRICTED"
    """Credential is recognized but access is restricted."""

    EXPIRED = "EXPIRED"
    """Provider explicitly reports expiration."""

    DISABLED = "DISABLED"
    """Provider explicitly reports credential is disabled."""

    NOT_ACCEPTED = "NOT_ACCEPTED"
    """Provider rejects authentication without specifying reason."""

    QUOTA_OR_BILLING_BLOCKED = "QUOTA_OR_BILLING_BLOCKED"
    """Provider reports quota, billing, or spending restriction."""

    PERMISSION_RESTRICTED = "PERMISSION_RESTRICTED"
    """Credential lacks permission for requested operation."""

    API_OR_PROJECT_RESTRICTED = "API_OR_PROJECT_RESTRICTED"
    """API, project, workspace, or service unavailable/restricted."""

    RATE_LIMITED = "RATE_LIMITED"
    """Request rejected due to rate limits."""

    NETWORK_ERROR = "NETWORK_ERROR"
    """Provider unreachable due to connection/network failure."""

    UNKNOWN = "UNKNOWN"
    """Response doesn't provide enough information to determine status."""


class TriageResult(StrEnum):
    """Local triage assessment before verification."""

    HIGH_CONFIDENCE = "high_confidence"
    """Strong local evidence of genuine credential."""

    MEDIUM_CONFIDENCE = "medium_confidence"
    """Moderate local evidence."""

    LOW_CONFIDENCE = "low_confidence"
    """Weak local evidence."""

    INCONCLUSIVE = "inconclusive"
    """Cannot reliably assess locally."""

    FILTERED = "filtered"
    """Filtered as placeholder/test/example."""


class CredentialOccurrence(BaseModel):
    """Single occurrence of a credential in commit history."""

    repository: str = Field(description="Repository full name")
    commit_sha: str = Field(description="Commit SHA")
    commit_url: str = Field(description="Commit URL")
    commit_timestamp: datetime = Field(description="Commit timestamp")
    file_path: str = Field(description="File path")
    line_number: int | None = Field(default=None, description="Line number if available")
    line_type: str = Field(description="added or removed")
    detected_provider: str | None = Field(default=None, description="Provider detected by pattern")
    detection_score: float = Field(description="Original detection score")
    positive_evidence: list[str] = Field(default_factory=list, description="Structural evidence")
    present_at_head: bool | None = Field(
        default=None, description="Whether credential is still at HEAD"
    )
    finding_id: int | None = Field(default=None, description="Database finding ID if persisted")


class CredentialIdentity(BaseModel):
    """Unique credential identity with all its occurrences.

    Uses fingerprint for deduplication without storing raw values.
    """

    credential_id: str = Field(
        default_factory=lambda: f"CRED-{uuid4().hex[:8].upper()}",
        description="Unique credential identifier",
    )
    fingerprint: str = Field(description="Versioned keyed HMAC fingerprint; never a raw credential")
    provider: str | None = Field(default=None, description="Identified provider")
    secret_type: str | None = Field(default=None, description="Secret type")
    triage_result: TriageResult = Field(description="Local triage assessment")
    triage_confidence: float = Field(default=0.0, description="Local format confidence (0-1)")
    occurrences: list[CredentialOccurrence] = Field(
        default_factory=list, description="All commit occurrences"
    )
    first_seen: datetime = Field(description="Earliest occurrence timestamp")
    last_seen: datetime = Field(description="Latest occurrence timestamp")
    total_occurrences: int = Field(default=1, description="Total occurrence count")


class VerificationResult(BaseModel):
    """Result of a single credential verification attempt."""

    credential_id: str = Field(description="Credential identifier")
    provider: str = Field(description="Provider being verified")
    verification_timestamp: datetime = Field(
        default_factory=datetime.now, description="When verification occurred"
    )
    tested_endpoint: str = Field(description="Verification endpoint used")
    http_status: int | None = Field(default=None, description="HTTP status code")
    provider_error_code: str | None = Field(
        default=None, description="Provider-specific error code"
    )
    status: CredentialStatus = Field(description="Final status classification")
    explanation: str = Field(description="Human-readable explanation")
    raw_error_message: str | None = Field(
        default=None, description="Ephemeral provider response detail; never persist or export"
    )
    verification_method: str = Field(default="curl", description="Verification method used")
    request_timeout: bool = Field(default=False, description="Whether request timed out")

    def is_active(self) -> bool:
        """Check if credential is actively accepted by provider."""
        return self.status == CredentialStatus.ALIVE

    def is_definitively_invalid(self) -> bool:
        """Check if credential is definitively invalid (revoked/expired/disabled)."""
        return self.status in {
            CredentialStatus.REVOKED,
            CredentialStatus.EXPIRED,
            CredentialStatus.DISABLED,
        }


class VerificationHistory(BaseModel):
    """Historical verification results for a credential."""

    credential_id: str = Field(description="Credential identifier")
    attempts: list[VerificationResult] = Field(
        default_factory=list, description="All verification attempts"
    )

    @property
    def latest_result(self) -> VerificationResult | None:
        """Get most recent verification result."""
        if not self.attempts:
            return None
        return max(self.attempts, key=lambda x: x.verification_timestamp)

    @property
    def status_changed(self) -> bool:
        """Check if status has changed between attempts."""
        if len(self.attempts) < 2:
            return False
        statuses = [a.status for a in self.attempts]
        return len(set(statuses)) > 1


class VerificationSummary(BaseModel):
    """Summary statistics for a verification run."""

    run_id: str = Field(description="Verification run identifier")
    scan_id: str | None = Field(default=None, description="Associated scan ID")
    started_at: datetime = Field(description="Run start time")
    finished_at: datetime | None = Field(default=None, description="Run finish time")

    # Commit and finding stats
    total_commits_examined: int = Field(default=0)
    total_extracted_findings: int = Field(default=0)
    total_unique_credentials: int = Field(default=0)
    total_duplicate_occurrences: int = Field(default=0)
    total_locally_assessed: int = Field(default=0)

    # Verification stats
    total_verification_requests: int = Field(default=0)
    total_alive: int = Field(default=0)
    total_revoked: int = Field(default=0)
    total_restricted: int = Field(default=0)
    total_expired: int = Field(default=0)
    total_disabled: int = Field(default=0)
    total_not_accepted: int = Field(default=0)
    total_quota_or_billing_blocked: int = Field(default=0)
    total_permission_restricted: int = Field(default=0)
    total_api_or_project_restricted: int = Field(default=0)
    total_rate_limited: int = Field(default=0)
    total_network_error: int = Field(default=0)
    total_unknown: int = Field(default=0)

    # Provider breakdown
    provider_stats: dict[str, dict[str, int]] = Field(
        default_factory=dict,
        description="Status counts per provider",
    )

    def record_verification(self, provider: str, status: CredentialStatus):
        """Record a verification result in the summary."""
        self.total_verification_requests += 1

        # Update total counts
        status_field_map = {
            CredentialStatus.ALIVE: "total_alive",
            CredentialStatus.REVOKED: "total_revoked",
            CredentialStatus.RESTRICTED: "total_restricted",
            CredentialStatus.EXPIRED: "total_expired",
            CredentialStatus.DISABLED: "total_disabled",
            CredentialStatus.NOT_ACCEPTED: "total_not_accepted",
            CredentialStatus.QUOTA_OR_BILLING_BLOCKED: "total_quota_or_billing_blocked",
            CredentialStatus.PERMISSION_RESTRICTED: "total_permission_restricted",
            CredentialStatus.API_OR_PROJECT_RESTRICTED: "total_api_or_project_restricted",
            CredentialStatus.RATE_LIMITED: "total_rate_limited",
            CredentialStatus.NETWORK_ERROR: "total_network_error",
            CredentialStatus.UNKNOWN: "total_unknown",
        }

        field_name = status_field_map.get(status)
        if field_name:
            current_value = getattr(self, field_name)
            setattr(self, field_name, current_value + 1)

        # Update provider breakdown
        if provider not in self.provider_stats:
            self.provider_stats[provider] = {}

        status_str = status.value
        self.provider_stats[provider][status_str] = (
            self.provider_stats[provider].get(status_str, 0) + 1
        )
