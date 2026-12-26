#!/usr/bin/env python3
"""V5.2 + V5.3 Complete Integration - PowerShell Bridge Script (FIXED)

This Python script is called by PowerShell after V5.2 scanning completes.
It takes the found credentials and performs V5.3 automatic verification.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.scanner.models import ScanFinding
from app.storage.db import connect, migrate
from app.verification.orchestrator import VerificationOrchestrator
from app.verification.storage import VerificationStore


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="V5.3 verification bridge for V5.2 findings")
    parser.add_argument("--findings-json", required=True, help="JSON file with findings from V5.2")
    parser.add_argument("--db", default="data/CodeSentry.db", help="Database path")
    parser.add_argument("--scan-id", default=None, help="Scan ID")
    return parser.parse_args()


def main():
    """Main entry point."""
    print(
        "Live credential verification is disabled until an owner-authorized "
        "workflow is implemented. No provider request was sent.",
        file=sys.stderr,
    )
    return 2

    args = parse_args()

    # Load findings from JSON (handle UTF-8 BOM from PowerShell)
    findings_path = Path(args.findings_json)
    if not findings_path.exists():
        print(f"ERROR: Findings file not found: {findings_path}", file=sys.stderr)
        return 1

    try:
        with open(findings_path, encoding="utf-8-sig") as f:
            findings = json.load(f)
    except Exception as e:
        print(f"ERROR: Failed to load JSON: {e}", file=sys.stderr)
        return 1

    # Ensure findings is a list
    if isinstance(findings, dict):
        findings = [findings]
    elif not isinstance(findings, list):
        print(f"ERROR: Findings must be a list or dict, got {type(findings)}", file=sys.stderr)
        return 1

    if not findings:
        print("No findings to verify")
        return 0

    print("=" * 100)
    print("V5.3 AUTOMATIC CREDENTIAL VERIFICATION")
    print("=" * 100)
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Findings to verify: {len(findings)}")
    print("=" * 100)
    print()

    # Set up database
    conn = connect(args.db)
    migrate(conn)

    # Initialize verification
    scan_id = args.scan_id or f"v52-scan-{int(datetime.now(UTC).timestamp())}"
    orchestrator = VerificationOrchestrator(scan_id=scan_id)
    verification_store = VerificationStore(conn)

    # Process each finding using the CORRECT API
    for idx, finding in enumerate(findings, 1):
        try:
            credential_value = finding.get("value", "")
            provider = finding.get("provider", "Unknown")
            repo = finding.get("repo", "")
            commit_url = finding.get("commit_url", "")
            file_path = finding.get("file", "")

            if not credential_value or not commit_url:
                continue

            # Extract commit SHA from URL
            commit_sha = commit_url.split("/")[-1] if commit_url else "unknown"

            # Create ScanFinding object (required by add_finding method)
            scan_finding = ScanFinding(
                repository=repo,
                commit_sha=commit_sha,
                commit_timestamp=datetime.now(UTC).isoformat(),
                file_path=file_path,
                line_start=0,
                provider=provider,
                secret_type=finding.get("type", "unknown"),
                score=0.9,
                level="HIGH",
                positive_evidence=[],
                discovery_method="v52_commit_search",
            )

            # Add to orchestrator using the CORRECT API
            orchestrator.add_finding(
                finding=scan_finding,
                credential_value=credential_value,
                commit_url=commit_url,
                present_at_head=None,
            )

        except Exception as e:
            print(f"WARNING: Failed to process finding {idx}: {e}", file=sys.stderr)
            continue

    # Finalize and verify
    print("Deduplicating credentials...")
    orchestrator.finalize_collection()

    unique_count = len(orchestrator.credentials)
    print(f"Unique credentials to verify: {unique_count}")
    print()

    if unique_count == 0:
        print("No credentials to verify after deduplication")
        conn.close()
        return 0

    print("Starting verification...")
    print()

    # Verify all
    orchestrator.verify_all()
    orchestrator.finalize()

    # Get summary
    summary = orchestrator.get_summary()

    print()
    print("=" * 100)
    print("VERIFICATION RESULTS")
    print("=" * 100)
    print(f"Total verified: {summary.total_verification_requests}")
    print(f"  ALIVE: {summary.total_alive}")
    print(f"  REVOKED: {summary.total_revoked}")
    print(f"  NOT_ACCEPTED: {summary.total_not_accepted}")
    print(f"  RESTRICTED: {summary.total_restricted}")
    print(f"  NETWORK_ERROR: {summary.total_network_errors}")
    print()

    # Collect detailed results
    results = []
    for identity in orchestrator.identities.values():
        verification_result = orchestrator.verification_results.get(identity.credential_id)
        if verification_result:
            for occurrence in identity.occurrences:
                results.append(
                    {
                        "credential_id": identity.credential_id,
                        "provider": identity.provider,
                        "status": verification_result.status.value,
                        "http_status": verification_result.http_status,
                        "explanation": verification_result.explanation,
                        "repo": occurrence.repository,
                        "commit_url": occurrence.commit_url,
                        "file": occurrence.file_path,
                    }
                )

    # Save results to database
    try:
        for identity in orchestrator.identities.values():
            credential_id = verification_store.save_credential(identity)
            for occurrence in identity.occurrences:
                verification_store.save_occurrence(occurrence, credential_id)

        for result_obj in orchestrator.verification_results.values():
            verification_store.save_verification(result_obj)

        verification_store.save_verification_run(summary)
        conn.commit()
    except Exception as e:
        print(f"WARNING: Failed to save to database: {e}", file=sys.stderr)

    # Export results to JSON for PowerShell (without BOM)
    output_file = findings_path.parent / f"verification_results_{scan_id}.json"
    try:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"Results saved to: {output_file}")
    except Exception as e:
        print(f"WARNING: Failed to export results: {e}", file=sys.stderr)

    print()

    # Show ALIVE credentials
    if summary.total_alive > 0:
        print("=" * 100)
        print(f"CRITICAL ALERT: {summary.total_alive} ACTIVE CREDENTIAL(S) DETECTED!")
        print("=" * 100)
        print()

        for result in results:
            if result["status"] == "ALIVE":
                print(f"ACTIVE CREDENTIAL: {result['credential_id']}")
                print(f"  Provider: {result['provider']}")
                print(f"  Status: ALIVE (HTTP {result['http_status']})")
                print(f"  Explanation: {result['explanation']}")
                print(f"  Repository: {result['repo']}")
                print(f"  File: {result['file']}")
                print(f"  Commit URL: {result['commit_url']}")
                print()

        print("=" * 100)
        print("ACTION REQUIRED: Visit the commit URLs above and REVOKE these credentials!")
        print("=" * 100)

    conn.close()

    return 0 if summary.total_alive == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\nInterrupted by user", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\n\nERROR: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)
