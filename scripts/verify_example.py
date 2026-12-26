"""Example script demonstrating V5.3 credential verification workflow.

This script shows how to:
1. Use existing commit-scanning functionality
2. Extract credentials from findings
3. Perform provider-specific verification
4. Generate reports and export results
"""

import logging
from datetime import datetime, timedelta
from pathlib import Path

from app.detection.pipeline import create_pipeline
from app.github.client import GitHubClient
from app.scanner.models import ScanConfig
from app.scanner.scanner import RepositoryScanner
from app.storage.db import get_connection, migrate
from app.verification import (
    VerificationOrchestrator,
    print_full_report,
    print_verification_progress,
)
from app.verification.exporter import (
    export_verification_csv,
    export_verification_json,
)
from app.verification.storage import VerificationStore

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def scan_and_verify_repository(
    owner: str,
    repo: str,
    github_token: str,
    days_back: int = 3,
    output_dir: Path | None = None,
):
    """Scan repository and verify found credentials.

    Args:
        owner: Repository owner
        repo: Repository name
        github_token: GitHub API token
        days_back: How many days back to scan
        output_dir: Directory for output files
    """
    if output_dir is None:
        output_dir = Path("verification_results")
    output_dir.mkdir(exist_ok=True)

    logger.info(f"Starting V5.3 verification for {owner}/{repo}")

    # Step 1: Initialize components
    logger.info("Initializing GitHub client and scanner")
    github_client = GitHubClient(token=github_token)
    detection_pipeline = create_pipeline()

    # Configure scan
    since = (datetime.utcnow() - timedelta(days=days_back)).isoformat()
    scan_config = ScanConfig(
        owner=owner,
        repo=repo,
        since=since,
        max_commits=100,
        max_files_per_commit=50,
    )

    # Step 2: Scan repository for credentials
    logger.info(f"Scanning commits from last {days_back} days")
    scanner = RepositoryScanner(
        client=github_client,
        detection_pipeline=detection_pipeline,
    )

    scan_result = scanner.scan_repository(scan_config)

    logger.info(
        f"Scan completed: {scan_result.statistics.commits_processed} commits, "
        f"{scan_result.statistics.high_findings} HIGH findings"
    )

    if not scan_result.findings:
        logger.info("No findings detected")
        return

    # Step 3: Prepare findings for verification
    # Note: In the real integration, we would extract raw credential values
    # during the scanning process. For this example, we'll simulate it.
    logger.info("Preparing findings for verification")

    findings_with_values = []
    for finding in scan_result.findings:
        # In real implementation, extract raw value from candidate
        # For demo, we'll skip findings without extractable values
        if finding.provider in {"OpenAI", "Anthropic", "Google", "OpenRouter"}:
            # This is where you'd extract the actual credential value
            # For now, we'll note that this would come from the candidate object
            logger.debug(f"Found {finding.provider} credential in {finding.file_path}")

            # In real usage:
            # credential_value = candidate.value  # From Candidate object
            # commit_url = f"https://github.com/{owner}/{repo}/commit/{finding.commit_sha}"
            # findings_with_values.append((finding, credential_value, commit_url))

    if not findings_with_values:
        logger.info("No verifiable credentials found (OpenAI, Anthropic, Google, OpenRouter)")
        return

    # Step 4: Perform verification
    logger.info(f"Verifying {len(findings_with_values)} credentials")

    orchestrator = VerificationOrchestrator(scan_id=scan_result.scan_run.scan_id)

    # Add findings
    for finding, credential_value, commit_url in findings_with_values:
        orchestrator.add_finding(finding, credential_value, commit_url)

    # Finalize collection and deduplicate
    orchestrator.finalize_collection()

    logger.info(f"Deduplicated to {len(orchestrator.identities)} unique credentials")

    # Verify all credentials
    orchestrator.verify_all(progress_callback=print_verification_progress)

    # Finalize
    orchestrator.finalize()

    # Step 5: Generate reports
    logger.info("Generating reports")

    # Terminal report
    print_full_report(orchestrator, include_detailed=True)

    # Export CSV
    csv_path = output_dir / f"verification_{owner}_{repo}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    export_verification_csv(orchestrator, csv_path)
    logger.info(f"CSV exported to {csv_path}")

    # Export JSON
    json_path = output_dir / f"verification_{owner}_{repo}_{datetime.now():%Y%m%d_%H%M%S}.json"
    export_verification_json(orchestrator, json_path, include_occurrences=True)
    logger.info(f"JSON exported to {json_path}")

    # Step 6: Persist to database
    logger.info("Persisting results to database")
    conn = get_connection("data/github_secret_monitor.db")
    migrate(conn)

    store = VerificationStore(conn)

    # Save all credentials and their occurrences
    for identity in orchestrator.identities.values():
        credential_id = store.save_credential(identity)
        for occurrence in identity.occurrences:
            store.save_occurrence(occurrence, credential_id)

    # Save all verification results
    for result in orchestrator.verification_results.values():
        store.save_verification(result)

    # Save run summary
    store.save_verification_run(orchestrator.get_summary())

    conn.commit()
    conn.close()

    logger.info("V5.3 verification completed successfully")


def demo_with_synthetic_data():
    """Demo verification with synthetic test data."""
    from app.scanner.models import ScanFinding
    from app.verification import verify_findings

    logger.info("Running V5.3 demo with synthetic data")

    # Create synthetic findings
    synthetic_findings = [
        (
            ScanFinding(
                repository="example/repo1",
                commit_sha="a" * 40,
                commit_timestamp=datetime.now(),
                file_path="config/settings.py",
                line_start=42,
                line_end=42,
                provider="OpenAI",
                secret_type="api_key",
                score=95.0,
                level="HIGH",
                positive_evidence=["Strong OpenAI pattern", "Variable name: OPENAI_API_KEY"],
                discovery_method="patch",
            ),
            "sk-test-1234567890abcdefghijklmnopqrstuvwxyz",  # Fake OpenAI key
            "https://github.com/example/repo1/commit/" + "a" * 40,
        ),
    ]

    # Run verification
    orchestrator = verify_findings(
        synthetic_findings,
        scan_id="demo-run",
        progress_callback=print_verification_progress,
    )

    # Print report
    print_full_report(orchestrator)

    # Export
    output_dir = Path("verification_results")
    output_dir.mkdir(exist_ok=True)

    export_verification_csv(orchestrator, output_dir / "demo_verification.csv")
    export_verification_json(orchestrator, output_dir / "demo_verification.json")

    logger.info("Demo completed")


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        # Run demo with synthetic data
        demo_with_synthetic_data()
    elif len(sys.argv) >= 4:
        # Scan actual repository
        owner = sys.argv[1]
        repo = sys.argv[2]
        github_token = sys.argv[3]
        days = int(sys.argv[4]) if len(sys.argv) > 4 else 3

        scan_and_verify_repository(owner, repo, github_token, days)
    else:
        print("Usage:")
        print("  Demo mode:      python verify_example.py demo")
        print(
            "  Scan repo:      python verify_example.py <owner> <repo> <github_token> [days_back]"
        )
        print()
        print("Examples:")
        print("  python verify_example.py demo")
        print("  python verify_example.py myorg myrepo ghp_abc123 7")
