"""Export utilities for verification results.

Provides CSV and JSON export for verification results with commit provenance.
"""

import csv
import json
from pathlib import Path
from typing import TextIO

from .models import VerificationSummary
from .orchestrator import VerificationOrchestrator


def export_verification_csv(
    orchestrator: VerificationOrchestrator,
    output_path: Path | str,
) -> None:
    """Export verification results to CSV.

    Args:
        orchestrator: Verification orchestrator with results
        output_path: Path to output CSV file
    """
    output_path = Path(output_path)

    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)

        # Header
        writer.writerow(
            [
                "Credential_ID",
                "Provider",
                "Status",
                "HTTP_Status",
                "Explanation",
                "Verification_Timestamp",
                "Triage_Result",
                "Triage_Confidence",
                "Total_Occurrences",
                "First_Seen",
                "Last_Seen",
                "Repositories",
                "Sample_Commit_URL",
                "Sample_File_Path",
                "Present_At_Head",
                "Error_Code",
            ]
        )

        # Get all results
        results = orchestrator.get_all_results()

        for identity, result in results:
            # Get unique repositories
            repos = set(occ.repository for occ in identity.occurrences)
            repos_str = "; ".join(sorted(repos))

            # Get sample occurrence
            sample_occ = identity.occurrences[0] if identity.occurrences else None
            sample_url = sample_occ.commit_url if sample_occ else ""
            sample_path = sample_occ.file_path if sample_occ else ""
            present_at_head = sample_occ.present_at_head if sample_occ else None

            writer.writerow(
                [
                    identity.credential_id,
                    result.provider,
                    result.status.value,
                    result.http_status or "",
                    result.explanation,
                    result.verification_timestamp.isoformat(),
                    identity.triage_result.value,
                    f"{identity.triage_confidence:.2f}",
                    identity.total_occurrences,
                    identity.first_seen.isoformat(),
                    identity.last_seen.isoformat(),
                    repos_str,
                    sample_url,
                    sample_path,
                    "Yes" if present_at_head else "No" if present_at_head is False else "Unknown",
                    result.provider_error_code or "",
                ]
            )


def export_verification_json(
    orchestrator: VerificationOrchestrator,
    output_path: Path | str,
    include_occurrences: bool = True,
) -> None:
    """Export verification results to JSON.

    Args:
        orchestrator: Verification orchestrator with results
        output_path: Path to output JSON file
        include_occurrences: Whether to include all occurrences (can be large)
    """
    output_path = Path(output_path)

    # Build JSON structure
    data = {
        "verification_run": {
            "run_id": orchestrator.run_id,
            "scan_id": orchestrator.scan_id,
            "started_at": orchestrator.started_at.isoformat(),
            "summary": _summary_to_dict(orchestrator.get_summary()),
        },
        "credentials": [],
    }

    # Get all results
    results = orchestrator.get_all_results()

    for identity, result in results:
        cred_data = {
            "credential_id": identity.credential_id,
            "provider": identity.provider,
            "secret_type": identity.secret_type,
            "triage": {
                "result": identity.triage_result.value,
                "confidence": identity.triage_confidence,
            },
            "verification": {
                "status": result.status.value,
                "http_status": result.http_status,
                "explanation": result.explanation,
                "timestamp": result.verification_timestamp.isoformat(),
                "endpoint": result.tested_endpoint,
                "error_code": result.provider_error_code,
                "timed_out": result.request_timeout,
            },
            "timeline": {
                "first_seen": identity.first_seen.isoformat(),
                "last_seen": identity.last_seen.isoformat(),
                "total_occurrences": identity.total_occurrences,
            },
            "repositories": list(set(occ.repository for occ in identity.occurrences)),
        }

        # Add occurrences if requested
        if include_occurrences:
            cred_data["occurrences"] = [
                {
                    "repository": occ.repository,
                    "commit_sha": occ.commit_sha,
                    "commit_url": occ.commit_url,
                    "commit_timestamp": occ.commit_timestamp.isoformat(),
                    "file_path": occ.file_path,
                    "line_number": occ.line_number,
                    "line_type": occ.line_type,
                    "detected_provider": occ.detected_provider,
                    "detection_score": occ.detection_score,
                    "present_at_head": occ.present_at_head,
                }
                for occ in identity.occurrences
            ]

        data["credentials"].append(cred_data)

    # Write JSON
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def export_summary_json(
    summary: VerificationSummary,
    output_path: Path | str,
) -> None:
    """Export verification summary to JSON.

    Args:
        summary: Verification summary
        output_path: Path to output JSON file
    """
    output_path = Path(output_path)

    data = _summary_to_dict(summary)

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _summary_to_dict(summary: VerificationSummary) -> dict:
    """Convert summary to dictionary.

    Args:
        summary: Verification summary

    Returns:
        Dictionary representation
    """
    return {
        "run_id": summary.run_id,
        "scan_id": summary.scan_id,
        "started_at": summary.started_at.isoformat(),
        "finished_at": summary.finished_at.isoformat() if summary.finished_at else None,
        "duration_seconds": (
            (summary.finished_at - summary.started_at).total_seconds()
            if summary.finished_at
            else None
        ),
        "collection": {
            "commits_examined": summary.total_commits_examined,
            "extracted_findings": summary.total_extracted_findings,
            "unique_credentials": summary.total_unique_credentials,
            "duplicate_occurrences": summary.total_duplicate_occurrences,
            "locally_assessed": summary.total_locally_assessed,
        },
        "verification": {
            "total_requests": summary.total_verification_requests,
            "alive": summary.total_alive,
            "revoked": summary.total_revoked,
            "restricted": summary.total_restricted,
            "expired": summary.total_expired,
            "disabled": summary.total_disabled,
            "not_accepted": summary.total_not_accepted,
            "quota_or_billing_blocked": summary.total_quota_or_billing_blocked,
            "permission_restricted": summary.total_permission_restricted,
            "api_or_project_restricted": summary.total_api_or_project_restricted,
            "rate_limited": summary.total_rate_limited,
            "network_error": summary.total_network_error,
            "unknown": summary.total_unknown,
        },
        "provider_breakdown": summary.provider_stats,
    }


def print_csv_to_stream(
    orchestrator: VerificationOrchestrator,
    output: TextIO,
) -> None:
    """Print CSV to stream (for stdout).

    Args:
        orchestrator: Verification orchestrator with results
        output: Output stream
    """
    writer = csv.writer(output)

    # Header
    writer.writerow(
        [
            "Credential_ID",
            "Provider",
            "Status",
            "HTTP",
            "Explanation",
            "Occurrences",
            "Repositories",
        ]
    )

    # Get all results
    results = orchestrator.get_all_results()

    for identity, result in results:
        repos = set(occ.repository for occ in identity.occurrences)

        writer.writerow(
            [
                identity.credential_id,
                result.provider,
                result.status.value,
                result.http_status or "N/A",
                result.explanation[:60],
                identity.total_occurrences,
                len(repos),
            ]
        )
