"""Terminal reporting for verification results.

Provides formatted console output for verification summaries and detailed results.
"""

import sys
from typing import TextIO

from .models import CredentialStatus, VerificationSummary
from .orchestrator import VerificationOrchestrator


def format_status_color(status: CredentialStatus) -> str:
    """Get status string with color (no ANSI codes on Windows by default).

    Args:
        status: Credential status

    Returns:
        Status string
    """
    # For Windows compatibility, return plain text
    # Color support could be added with colorama if needed
    return status.value


def print_verification_table(
    orchestrator: VerificationOrchestrator,
    output: TextIO = sys.stdout,
):
    """Print verification results table to terminal.

    Args:
        orchestrator: Verification orchestrator with results
        output: Output stream (default stdout)
    """
    results = orchestrator.get_all_results()

    if not results:
        output.write("\nNo verification results available.\n")
        return

    output.write("\n" + "=" * 120 + "\n")
    output.write("CREDENTIAL VERIFICATION RESULTS\n")
    output.write("=" * 120 + "\n\n")

    # Table header
    header = (
        f"{'Provider':<12} {'Credential ID':<16} {'Status':<28} {'HTTP':<5} {'Explanation':<45}"
    )
    output.write(header + "\n")
    output.write("-" * 120 + "\n")

    # Sort by provider, then status
    sorted_results = sorted(
        results, key=lambda x: (x[1].provider, x[1].status.value, x[0].credential_id)
    )

    # Print each result
    for identity, result in sorted_results:
        provider = result.provider[:12]
        cred_id = identity.credential_id[:16]
        status = result.status.value[:28]
        http = str(result.http_status) if result.http_status else "N/A"
        explanation = result.explanation[:45]

        row = f"{provider:<12} {cred_id:<16} {status:<28} {http:<5} {explanation:<45}"
        output.write(row + "\n")

    output.write("-" * 120 + "\n")


def print_verification_summary(
    summary: VerificationSummary,
    output: TextIO = sys.stdout,
):
    """Print verification summary statistics.

    Args:
        summary: Verification summary
        output: Output stream (default stdout)
    """
    output.write("\n" + "=" * 120 + "\n")
    output.write("VERIFICATION SUMMARY\n")
    output.write("=" * 120 + "\n\n")

    # Run information
    output.write(f"Run ID: {summary.run_id}\n")
    if summary.scan_id:
        output.write(f"Scan ID: {summary.scan_id}\n")
    output.write(f"Started: {summary.started_at.strftime('%Y-%m-%d %H:%M:%S')}\n")
    if summary.finished_at:
        duration = (summary.finished_at - summary.started_at).total_seconds()
        output.write(f"Finished: {summary.finished_at.strftime('%Y-%m-%d %H:%M:%S')}\n")
        output.write(f"Duration: {duration:.1f} seconds\n")
    output.write("\n")

    # Collection statistics
    output.write("COLLECTION STATISTICS\n")
    output.write("-" * 60 + "\n")
    output.write(f"  Total commits examined:        {summary.total_commits_examined:>8}\n")
    output.write(f"  Total extracted findings:      {summary.total_extracted_findings:>8}\n")
    output.write(f"  Total unique credentials:      {summary.total_unique_credentials:>8}\n")
    output.write(f"  Total duplicate occurrences:   {summary.total_duplicate_occurrences:>8}\n")
    output.write(f"  Total locally assessed:        {summary.total_locally_assessed:>8}\n")
    output.write("\n")

    # Verification statistics
    output.write("VERIFICATION STATISTICS\n")
    output.write("-" * 60 + "\n")
    output.write(f"  Total verification requests:   {summary.total_verification_requests:>8}\n")
    output.write(f"  ALIVE:                         {summary.total_alive:>8}\n")
    output.write(f"  REVOKED:                       {summary.total_revoked:>8}\n")
    output.write(f"  RESTRICTED:                    {summary.total_restricted:>8}\n")
    output.write(f"  EXPIRED:                       {summary.total_expired:>8}\n")
    output.write(f"  DISABLED:                      {summary.total_disabled:>8}\n")
    output.write(f"  NOT_ACCEPTED:                  {summary.total_not_accepted:>8}\n")
    output.write(f"  QUOTA_OR_BILLING_BLOCKED:      {summary.total_quota_or_billing_blocked:>8}\n")
    output.write(f"  PERMISSION_RESTRICTED:         {summary.total_permission_restricted:>8}\n")
    output.write(f"  API_OR_PROJECT_RESTRICTED:     {summary.total_api_or_project_restricted:>8}\n")
    output.write(f"  RATE_LIMITED:                  {summary.total_rate_limited:>8}\n")
    output.write(f"  NETWORK_ERROR:                 {summary.total_network_error:>8}\n")
    output.write(f"  UNKNOWN:                       {summary.total_unknown:>8}\n")
    output.write("\n")

    # Provider breakdown
    if summary.provider_stats:
        output.write("PROVIDER BREAKDOWN\n")
        output.write("-" * 60 + "\n")

        for provider in sorted(summary.provider_stats.keys()):
            stats = summary.provider_stats[provider]
            total = sum(stats.values())

            output.write(f"\n{provider}:\n")
            output.write(f"  Total verified:                {total:>8}\n")

            for status in sorted(stats.keys()):
                count = stats[status]
                output.write(f"  {status:<30} {count:>8}\n")

    output.write("\n" + "=" * 120 + "\n")


def print_detailed_results(
    orchestrator: VerificationOrchestrator,
    output: TextIO = sys.stdout,
):
    """Print detailed verification results with occurrences.

    Args:
        orchestrator: Verification orchestrator with results
        output: Output stream (default stdout)
    """
    results = orchestrator.get_all_results()

    if not results:
        output.write("\nNo detailed results available.\n")
        return

    output.write("\n" + "=" * 120 + "\n")
    output.write("DETAILED VERIFICATION RESULTS\n")
    output.write("=" * 120 + "\n")

    # Group by provider
    from collections import defaultdict

    by_provider = defaultdict(list)
    for identity, result in results:
        by_provider[result.provider].append((identity, result))

    for provider in sorted(by_provider.keys()):
        provider_results = by_provider[provider]

        output.write(f"\n{provider} ({len(provider_results)} credentials)\n")
        output.write("-" * 120 + "\n")

        for identity, result in sorted(
            provider_results, key=lambda x: (x[1].status.value, x[0].credential_id)
        ):
            output.write(f"\nCredential ID: {identity.credential_id}\n")
            output.write(f"  Status: {result.status.value}\n")
            output.write(f"  Explanation: {result.explanation}\n")
            output.write(f"  HTTP Status: {result.http_status or 'N/A'}\n")

            if result.provider_error_code:
                output.write(f"  Provider Error: {result.provider_error_code}\n")

            output.write(
                f"  Verified: {result.verification_timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n"
            )
            output.write(f"  Endpoint: {result.tested_endpoint}\n")

            # Occurrences
            output.write(f"\n  Occurrences ({len(identity.occurrences)}):\n")
            for occ in identity.occurrences[:5]:  # Show first 5
                output.write(f"    - {occ.repository} @ {occ.commit_sha[:8]}\n")
                output.write(f"      {occ.file_path}:{occ.line_number}\n")
                output.write(f"      {occ.commit_url}\n")

            if len(identity.occurrences) > 5:
                remaining = len(identity.occurrences) - 5
                output.write(f"    ... and {remaining} more occurrence(s)\n")

    output.write("\n" + "=" * 120 + "\n")


def print_active_credentials_alert(
    orchestrator: VerificationOrchestrator,
    output: TextIO = sys.stdout,
):
    """Print alert for active (ALIVE) credentials.

    Args:
        orchestrator: Verification orchestrator with results
        output: Output stream (default stdout)
    """
    active = orchestrator.get_results_by_status(CredentialStatus.ALIVE)

    if not active:
        output.write("\n✓ No active credentials detected.\n")
        return

    output.write("\n" + "!" * 120 + "\n")
    output.write("⚠ ALERT: ACTIVE CREDENTIALS DETECTED\n")
    output.write("!" * 120 + "\n\n")

    output.write(
        f"Found {len(active)} active credential(s) that are accepted by their providers.\n"
    )
    output.write("These credentials are exposed and should be revoked immediately.\n\n")

    for identity, result in active:
        output.write(f"Credential ID: {identity.credential_id}\n")
        output.write(f"  Provider: {result.provider}\n")
        output.write(f"  Status: {result.status.value}\n")
        output.write(
            f"  Repositories affected: {len(set(occ.repository for occ in identity.occurrences))}\n"
        )
        output.write(f"  Total occurrences: {len(identity.occurrences)}\n")
        output.write(f"  First seen: {identity.first_seen.strftime('%Y-%m-%d %H:%M:%S')}\n")
        output.write(f"  Last seen: {identity.last_seen.strftime('%Y-%m-%d %H:%M:%S')}\n")
        output.write("\n")

    output.write("!" * 120 + "\n")


def print_verification_progress(
    current: int,
    total: int,
    credential_id: str,
    provider: str,
    output: TextIO = sys.stdout,
):
    """Print verification progress.

    Args:
        current: Current credential number
        total: Total credentials to verify
        credential_id: Current credential ID
        provider: Current provider
        output: Output stream (default stdout)
    """
    percentage = (current / total * 100) if total > 0 else 0
    output.write(
        f"\r[{current}/{total}] ({percentage:.1f}%) Verifying {credential_id} with {provider}..."
    )
    output.flush()

    if current == total:
        output.write("\n")


def print_full_report(
    orchestrator: VerificationOrchestrator,
    include_detailed: bool = False,
    output: TextIO = sys.stdout,
):
    """Print complete verification report.

    Args:
        orchestrator: Verification orchestrator with results
        include_detailed: Whether to include detailed results
        output: Output stream (default stdout)
    """
    # Alert for active credentials
    print_active_credentials_alert(orchestrator, output)

    # Summary table
    print_verification_table(orchestrator, output)

    # Summary statistics
    print_verification_summary(orchestrator.get_summary(), output)

    # Detailed results if requested
    if include_detailed:
        print_detailed_results(orchestrator, output)
