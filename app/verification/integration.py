"""Seamless integration of V5.3 credential verification into scanning workflow.

This module provides automatic credential verification after commit scanning,
integrating the V5.3 verification system with the existing detection pipeline.
"""

import logging

from ..scanner.models import ScanFinding
from ..storage.store import Store
from ..verification.orchestrator import VerificationOrchestrator
from ..verification.provider_registry import PROVIDER_CAPABILITIES
from ..verification.storage import VerificationStore

logger = logging.getLogger(__name__)


class ScannerVerificationIntegration:
    """Integrates credential verification into the scanning workflow."""

    def __init__(
        self,
        store: Store,
        verification_store: VerificationStore,
        enabled: bool = False,
        verify_high_only: bool = True,
        supported_providers: set[str] | None = None,
    ):
        """Initialize verification integration.

        Args:
            store: Main database store
            verification_store: Verification database store
            enabled: Whether verification is enabled
            verify_high_only: Only verify HIGH-confidence findings
            supported_providers: Set of provider names to verify (None = all supported)
        """
        self.store = store
        self.verification_store = verification_store
        # There is no per-finding owner-authorization workflow. Never enable
        # collection or verification through this legacy integration.
        self.enabled = False
        if enabled:
            logger.warning(
                "Legacy verification enablement was ignored: owner authorization is unavailable"
            )
        self.verify_high_only = verify_high_only
        self.supported_providers = (
            frozenset(
                name
                for name, capability in PROVIDER_CAPABILITIES.items()
                if capability.adapter_available
            )
            if supported_providers is None
            else frozenset(supported_providers)
        )

    def should_verify_finding(self, finding: ScanFinding) -> bool:
        """Check if a finding should be verified.

        Args:
            finding: Scan finding

        Returns:
            True if should verify
        """
        # Provider identity and score cannot substitute for owner consent.
        return False

    def verify_scan_findings(
        self,
        run_id: int,
        scan_id: str | None = None,
        progress_callback=None,
    ) -> VerificationOrchestrator | None:
        """Verify all findings from a scan run.

        Args:
            run_id: Scan run ID
            scan_id: Optional scan identifier
            progress_callback: Optional progress callback

        Returns:
            VerificationOrchestrator with results, or None if disabled
        """
        logger.info("Credential verification is disabled pending per-finding owner authorization")
        return None

    def verify_during_scan(
        self,
        finding: ScanFinding,
        credential_value: str,
        commit_url: str,
        orchestrator: VerificationOrchestrator,
    ) -> bool:
        """Verify a credential during scanning (real-time mode).

        Args:
            finding: Scan finding
            credential_value: Raw credential value
            commit_url: Commit URL
            orchestrator: Verification orchestrator

        Returns:
            True if credential was added for verification
        """
        # Do not copy raw values into an orchestrator; callers receive an
        # explicit negative result until authorization is implemented.
        return False

    def _should_verify_stored_finding(self, finding) -> bool:
        """Check if a stored finding should be verified.

        Args:
            finding: Stored finding object

        Returns:
            True if should verify
        """
        return False


def create_verification_orchestrator_for_scan(
    scan_id: str | None = None,
) -> VerificationOrchestrator:
    """Create a verification orchestrator for a scan.

    Args:
        scan_id: Scan identifier

    Returns:
        VerificationOrchestrator instance
    """
    return VerificationOrchestrator(scan_id=scan_id)


def finalize_and_persist_verification(
    orchestrator: VerificationOrchestrator,
    verification_store: VerificationStore,
    conn,
) -> None:
    """Finalize verification and persist results to database.

    Args:
        orchestrator: Verification orchestrator
        verification_store: Verification storage
        conn: Database connection
    """
    if not orchestrator.identities:
        logger.info("No credentials to verify")
        return

    # Finalize collection
    orchestrator.finalize_collection()

    # Perform verification
    logger.info(f"Verifying {len(orchestrator.identities)} unique credentials")
    orchestrator.verify_all()

    # Finalize
    orchestrator.finalize()

    # Persist to database
    logger.info("Persisting verification results to database")

    # Save all credentials and occurrences
    for identity in orchestrator.identities.values():
        credential_id = verification_store.save_credential(identity)
        for occurrence in identity.occurrences:
            verification_store.save_occurrence(occurrence, credential_id)

    # Save all verification results
    for result in orchestrator.verification_results.values():
        verification_store.save_verification(result)

    # Save run summary
    verification_store.save_verification_run(orchestrator.get_summary())

    # Commit transaction
    conn.commit()

    logger.info(
        f"Verification complete: {orchestrator.summary.total_verification_requests} verified, "
        f"{orchestrator.summary.total_alive} ALIVE, "
        f"{orchestrator.summary.total_revoked} REVOKED"
    )


def get_verification_summary_text(orchestrator: VerificationOrchestrator) -> str:
    """Get verification summary as text.

    Args:
        orchestrator: Verification orchestrator

    Returns:
        Summary text
    """
    summary = orchestrator.get_summary()

    lines = [
        "",
        "=" * 80,
        "CREDENTIAL VERIFICATION SUMMARY",
        "=" * 80,
        f"Unique credentials: {summary.total_unique_credentials}",
        f"Verified: {summary.total_verification_requests}",
        f"  ALIVE: {summary.total_alive}",
        f"  REVOKED: {summary.total_revoked}",
        f"  NOT_ACCEPTED: {summary.total_not_accepted}",
        f"  RESTRICTED: {summary.total_restricted}",
        f"  NETWORK_ERROR: {summary.total_network_error}",
        "=" * 80,
    ]

    # Add active credential alert if any
    if summary.total_alive > 0:
        lines.extend(
            [
                "",
                "⚠ WARNING: Active credentials detected!",
                f"   {summary.total_alive} credential(s) are currently accepted by providers.",
                "   These should be revoked immediately.",
                "",
            ]
        )

    return "\n".join(lines)
