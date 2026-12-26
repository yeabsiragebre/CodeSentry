#!/usr/bin/env python3
"""V5.2 + V5.3 Bridge - SIMPLE DIRECT APPROACH

This script takes V5.2 commit search findings and verifies them using V5.3 adapters directly.
No complex orchestrator - just simple, direct verification.
"""

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.storage.db import connect, migrate
from app.verification.adapters import get_adapter
from app.verification.models import (
    CredentialIdentity,
    CredentialOccurrence,
    CredentialStatus,
    TriageResult,
    VerificationSummary,
)
from app.verification.storage import VerificationStore


def compute_fingerprint(value: str) -> str:
    """Compute SHA256 fingerprint of credential."""
    normalized = value.strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="V5.3 verification for V5.2 findings")
    parser.add_argument("--findings-json", required=True, help="JSON file with V5.2 findings")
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

    # Load findings from JSON (handle UTF-8 BOM)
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
        print("ERROR: Invalid findings format", file=sys.stderr)
        return 1

    if not findings:
        print("No findings to verify")
        return 0

    print("=" * 100)
    print("V5.3 AUTOMATIC CREDENTIAL VERIFICATION - DIRECT APPROACH")
    print("=" * 100)
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Findings loaded: {len(findings)}")
    print("=" * 100)
    print()

    # Set up database
    conn = connect(args.db)
    migrate(conn)
    verification_store = VerificationStore(conn)

    scan_id = args.scan_id or f"v52-{int(datetime.now(UTC).timestamp())}"

    # Deduplicate by fingerprint
    credentials_map = {}  # fingerprint -> (value, provider, occurrences)

    for finding in findings:
        value = finding.get("value", "")
        provider = finding.get("provider", "Unknown")
        repo = finding.get("repo", "")
        commit_url = finding.get("commit_url", "")
        file_path = finding.get("file", "")

        if not value or not commit_url:
            continue

        # Only verify known providers
        verifiable_providers = [
            "OpenAI",
            "Anthropic",
            "Google",
            "OpenRouter",
            "Baidu",
            "Alibaba",
            "Zhipu",
            "DeepSeek",
        ]
        if provider not in verifiable_providers:
            continue

        fingerprint = compute_fingerprint(value)
        commit_sha = commit_url.split("/")[-1] if "/" in commit_url else "unknown"

        occurrence = CredentialOccurrence(
            repository=repo,
            commit_sha=commit_sha,
            commit_url=commit_url,
            commit_timestamp=datetime.now(UTC).isoformat(),
            file_path=file_path,
            line_number=0,
            line_type="unknown",
            detected_provider=provider,
            detection_score=0.9,
            positive_evidence_json="",
            present_at_head=None,
            finding_id=None,
        )

        if fingerprint in credentials_map:
            _, _, occurrences = credentials_map[fingerprint]
            occurrences.append(occurrence)
        else:
            credentials_map[fingerprint] = (value, provider, [occurrence])

    unique_count = len(credentials_map)
    print(f"After deduplication: {unique_count} unique credentials to verify")
    print()

    if unique_count == 0:
        print("No verifiable credentials found")
        conn.close()
        return 0

    # Verify each unique credential
    verification_results = {}
    results_list = []

    stats = {
        "total": 0,
        "alive": 0,
        "revoked": 0,
        "not_accepted": 0,
        "restricted": 0,
        "network_error": 0,
    }

    print("Starting verification...")
    print()

    for idx, (fingerprint, (value, provider, occurrences)) in enumerate(credentials_map.items(), 1):
        cred_id = f"CRED-{fingerprint[:8].upper()}"

        print(
            f"[{idx}/{unique_count}] ({idx / unique_count * 100:.1f}%) Verifying {cred_id} with {provider}...",
            flush=True,
        )

        # Get adapter
        adapter = get_adapter(provider)
        if not adapter:
            print(f"  No adapter for {provider}")
            continue

        # Verify credential
        try:
            result = adapter.verify(value)
            stats["total"] += 1

            if result.status == CredentialStatus.ALIVE:
                stats["alive"] += 1
            elif result.status == CredentialStatus.REVOKED:
                stats["revoked"] += 1
            elif result.status == CredentialStatus.NOT_ACCEPTED:
                stats["not_accepted"] += 1
            elif result.status == CredentialStatus.RESTRICTED:
                stats["restricted"] += 1

            verification_results[cred_id] = result

            # Create identity
            identity = CredentialIdentity(
                credential_id=cred_id,
                fingerprint=fingerprint,
                provider=provider,
                secret_type=None,
                triage_result=TriageResult.LIKELY_SECRET,
                triage_confidence=0.9,
                first_seen=occurrences[0].commit_timestamp,
                last_seen=occurrences[-1].commit_timestamp,
                total_occurrences=len(occurrences),
                occurrences=occurrences,
            )

            # Save to database
            try:
                cred_id = verification_store.save_credential(identity)
                for occ in occurrences:
                    verification_store.save_occurrence(occ, cred_id)
                verification_store.save_verification(result)
            except Exception as e:
                print(f"  WARNING: Database save failed: {e}")

            # Collect results
            for occ in occurrences:
                results_list.append(
                    {
                        "credential_id": cred_id,
                        "provider": provider,
                        "status": result.status.value,
                        "http_status": result.http_status,
                        "explanation": result.explanation,
                        "repo": occ.repository,
                        "commit_url": occ.commit_url,
                        "file": occ.file_path,
                    }
                )

        except Exception as e:
            print(f"  ERROR: {e}")
            stats["network_error"] += 1
            continue

    # Save summary
    summary = VerificationSummary(
        run_id=scan_id,
        scan_id=scan_id,
        timestamp=datetime.now(UTC).isoformat(),
        total_verification_requests=stats["total"],
        total_alive=stats["alive"],
        total_revoked=stats["revoked"],
        total_not_accepted=stats["not_accepted"],
        total_restricted=stats["restricted"],
        total_network_errors=stats["network_error"],
        total_unique_credentials=unique_count,
        total_duplicate_occurrences=sum(len(occs) - 1 for _, _, occs in credentials_map.values()),
    )

    try:
        verification_store.save_verification_run(summary)
        conn.commit()
    except Exception as e:
        print(f"WARNING: Failed to save summary: {e}")

    print()
    print("=" * 100)
    print("VERIFICATION RESULTS")
    print("=" * 100)
    print(f"Total verified: {stats['total']}")
    print(f"  ALIVE: {stats['alive']}")
    print(f"  REVOKED: {stats['revoked']}")
    print(f"  NOT_ACCEPTED: {stats['not_accepted']}")
    print(f"  RESTRICTED: {stats['restricted']}")
    print(f"  NETWORK_ERROR: {stats['network_error']}")
    print()

    # Export results
    output_file = findings_path.parent / f"verification_results_{scan_id}.json"
    try:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results_list, f, indent=2, ensure_ascii=False)
        print(f"Results saved to: {output_file}")
    except Exception as e:
        print(f"WARNING: Failed to export: {e}")

    print()

    # Show ALIVE credentials
    if stats["alive"] > 0:
        print("=" * 100)
        print(f"CRITICAL ALERT: {stats['alive']} ACTIVE CREDENTIAL(S) DETECTED!")
        print("=" * 100)
        print()

        for result in results_list:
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

    return 0 if stats["alive"] == 0 else 1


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
