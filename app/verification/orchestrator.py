"""Main verification orchestrator for credential verification.

Coordinates the complete verification workflow: extraction, deduplication,
triage, provider verification, and result aggregation.
"""

import logging
from datetime import datetime
from uuid import uuid4

from ..scanner.models import ScanFinding
from .fingerprint import (
    compute_fingerprint,
    triage_credential,
)
from .models import (
    CredentialIdentity,
    CredentialOccurrence,
    CredentialStatus,
    TriageResult,
    VerificationHistory,
    VerificationResult,
    VerificationSummary,
)

logger = logging.getLogger(__name__)


class VerificationOrchestrator:
    """Orchestrates credential verification workflow."""

    def __init__(self, scan_id: str | None = None):
        """Initialize orchestrator.

        Args:
            scan_id: Associated scan ID if applicable
        """
        self.scan_id = scan_id
        self.run_id = str(uuid4())
        self.started_at = datetime.now()

        # Credential tracking
        # Keep only keyed identities and occurrence metadata; never retain the
        # raw candidate after add_finding returns.
        self.credentials: dict[str, list[CredentialOccurrence]] = {}
        self.local_assessments: dict[str, tuple[TriageResult, float]] = {}
        self.identities: dict[str, CredentialIdentity] = {}
        self.verification_results: dict[str, VerificationResult] = {}
        self.verification_history: dict[str, VerificationHistory] = {}

        # Summary statistics
        self.summary = VerificationSummary(
            run_id=self.run_id,
            scan_id=self.scan_id,
            started_at=self.started_at,
        )

    def add_finding(
        self,
        finding: ScanFinding,
        credential_value: str,
        commit_url: str,
        present_at_head: bool | None = None,
    ):
        """Add a finding and discard its raw value after local correlation.

        Args:
            finding: Scan finding object
            credential_value: Raw candidate, used only for HMAC and local triage
            commit_url: URL to commit
            present_at_head: Whether credential is still at repository HEAD
        """
        # Compute fingerprint for deduplication
        fingerprint = compute_fingerprint(credential_value)
        triage_result, triage_confidence = triage_credential(
            credential_value,
            finding.provider,
            finding.score,
            finding.positive_evidence,
            finding.file_path,
        )

        # Create occurrence
        occurrence = CredentialOccurrence(
            repository=finding.repository,
            commit_sha=finding.commit_sha,
            commit_url=commit_url,
            commit_timestamp=finding.commit_timestamp,
            file_path=finding.file_path,
            line_number=finding.line_start,
            line_type="added",  # Assume added for now
            detected_provider=finding.provider,
            detection_score=finding.score,
            positive_evidence=finding.positive_evidence,
            present_at_head=present_at_head,
        )

        # Add to credentials map
        if fingerprint in self.credentials:
            # Add to existing occurrences
            self.credentials[fingerprint].append(occurrence)
            self.summary.total_duplicate_occurrences += 1
        else:
            # New identity; raw candidate leaves this method's scope.
            self.credentials[fingerprint] = [occurrence]
            self.local_assessments[fingerprint] = (triage_result, triage_confidence)
            self.summary.total_unique_credentials += 1

        self.summary.total_extracted_findings += 1

    def finalize_collection(self):
        """Finalize credential collection and create identities."""
        logger.info(f"Finalizing {len(self.credentials)} unique credentials")

        # Create identities from fingerprints and metadata only.
        self.identities = {}
        for fingerprint, occurrences in self.credentials.items():
            ordered = sorted(occurrences, key=lambda item: item.commit_timestamp)
            triage_result, triage_confidence = self.local_assessments[fingerprint]
            self.identities[fingerprint] = CredentialIdentity(
                fingerprint=fingerprint,
                provider=ordered[0].detected_provider,
                triage_result=triage_result,
                triage_confidence=triage_confidence,
                occurrences=ordered,
                first_seen=ordered[0].commit_timestamp,
                last_seen=ordered[-1].commit_timestamp,
                total_occurrences=len(ordered),
            )

        logger.info(f"Created {len(self.identities)} credential identities")

    def verify_all(self, progress_callback=None):
        """Refuse live provider checks until owner authorization is supported.

        A provider request must not be made for a public-discovery finding. The
        current model has no authorization proof attached to each credential,
        so fail closed before contacting any adapter.
        """
        raise RuntimeError(
            "Live provider verification is disabled until owner authorization "
            "is implemented per credential. No provider requests were sent."
        )

    def finalize(self):
        """Finalize verification run."""
        self.summary.finished_at = datetime.now()
        self.summary.total_locally_assessed = len(self.identities)

        logger.info(f"Verification run {self.run_id} completed")
        logger.info(
            f"Verified {self.summary.total_verification_requests} credentials: "
            f"{self.summary.total_alive} ALIVE, "
            f"{self.summary.total_revoked} REVOKED, "
            f"{self.summary.total_not_accepted} NOT_ACCEPTED"
        )

    def get_summary(self) -> VerificationSummary:
        """Get verification summary.

        Returns:
            VerificationSummary object
        """
        return self.summary

    def get_credential_identity(self, credential_id: str) -> CredentialIdentity | None:
        """Get credential identity by ID.

        Args:
            credential_id: Credential identifier

        Returns:
            CredentialIdentity or None
        """
        for identity in self.identities.values():
            if identity.credential_id == credential_id:
                return identity
        return None

    def get_verification_result(self, credential_id: str) -> VerificationResult | None:
        """Get verification result by credential ID.

        Args:
            credential_id: Credential identifier

        Returns:
            VerificationResult or None
        """
        return self.verification_results.get(credential_id)

    def get_verification_history(self, credential_id: str) -> VerificationHistory | None:
        """Get verification history by credential ID.

        Args:
            credential_id: Credential identifier

        Returns:
            VerificationHistory or None
        """
        return self.verification_history.get(credential_id)

    def get_results_by_status(
        self, status: CredentialStatus
    ) -> list[tuple[CredentialIdentity, VerificationResult]]:
        """Get all results with specific status.

        Args:
            status: Credential status to filter by

        Returns:
            List of (identity, result) tuples
        """
        results = []
        for cred_id, result in self.verification_results.items():
            if result.status == status:
                identity = self.get_credential_identity(cred_id)
                if identity:
                    results.append((identity, result))
        return results

    def get_results_by_provider(
        self, provider: str
    ) -> list[tuple[CredentialIdentity, VerificationResult]]:
        """Get all results for specific provider.

        Args:
            provider: Provider name

        Returns:
            List of (identity, result) tuples
        """
        results = []
        for cred_id, result in self.verification_results.items():
            if result.provider == provider:
                identity = self.get_credential_identity(cred_id)
                if identity:
                    results.append((identity, result))
        return results

    def get_all_results(
        self,
    ) -> list[tuple[CredentialIdentity, VerificationResult]]:
        """Get all verification results with their identities.

        Returns:
            List of (identity, result) tuples
        """
        results = []
        for cred_id, result in self.verification_results.items():
            identity = self.get_credential_identity(cred_id)
            if identity:
                results.append((identity, result))
        return results


def verify_findings(
    findings_with_values: list[tuple[ScanFinding, str, str]],
    scan_id: str | None = None,
    progress_callback=None,
) -> VerificationOrchestrator:
    """Verify a list of findings with their credential values.

    Args:
        findings_with_values: List of (finding, credential_value, commit_url) tuples
        scan_id: Optional scan ID
        progress_callback: Optional progress callback

    Returns:
        VerificationOrchestrator with results
    """
    orchestrator = VerificationOrchestrator(scan_id=scan_id)

    # Add all findings
    logger.info(f"Adding {len(findings_with_values)} findings for verification")
    for finding, credential_value, commit_url in findings_with_values:
        orchestrator.add_finding(finding, credential_value, commit_url)

    # Finalize collection
    orchestrator.finalize_collection()

    # Verify all
    orchestrator.verify_all(progress_callback=progress_callback)

    # Finalize
    orchestrator.finalize()

    return orchestrator
