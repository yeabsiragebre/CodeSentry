"""Real-world validation runner.

Executes controlled validation scans against an explicit repository allowlist.

Usage:
    python scripts/run_validation.py [options]

Options:
    --limit N                   Limit to first N repositories
    --since TIMESTAMP           Scan commits after this ISO 8601 timestamp
    --until TIMESTAMP           Scan commits before this ISO 8601 timestamp
    --max-commits N             Maximum commits per repository (default: 100)
    --max-requests N            Maximum total GitHub API requests (default: 1000)
    --max-requests-per-repo N   Maximum requests per repository (optional)
    --rate-limit-reserve N      Reserve N requests for safety (default: 500)
    --run-id ID                 Custom validation run ID

Environment:
    GITHUB_TOKEN - GitHub personal access token (required)

Safety:
    - Uses explicit repository allowlist (validation/repositories.json)
    - Does NOT automatically discover repositories
    - Does NOT store raw credential values for third-party repos
    - Does NOT test whether credentials work
    - Respects resource budgets and rate limits
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

# Add project root to path for direct script execution
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github import GitHubClient, RequestBudget, apply_rate_limit_reserve  # noqa: E402
from app.scanner import RepositoryScanner, ScanConfig  # noqa: E402
from app.validation import (  # noqa: E402
    ValidationBudget,
    ValidationRepository,
    ValidationResult,
    ValidationRun,
)
from app.validation.models import FindingSummary  # noqa: E402

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


def load_repositories(limit: int | None = None, offset: int = 0) -> list[ValidationRepository]:
    """Load repository list from validation/repositories.json.

    Args:
        limit: Optional limit on number of repositories
        offset: Number of repositories to skip (for batching)

    Returns:
        List of ValidationRepository objects
    """
    repo_file = project_root / "validation" / "repositories.json"

    if not repo_file.exists():
        raise FileNotFoundError(f"Repository list not found: {repo_file}")

    with open(repo_file, encoding="utf-8") as f:
        repos_data = json.load(f)

    repositories = []
    for repo_data in repos_data:
        repo = ValidationRepository(
            owner=repo_data["owner"],
            repo=repo_data["repo"],
            reason=repo_data.get("reason", ""),
            language=repo_data.get("language"),
            authorized=repo_data.get("authorized", False),
            expected_category=repo_data.get("expected_category"),
            notes=repo_data.get("notes"),
        )
        repositories.append(repo)

    # Apply offset and limit
    repositories = repositories[offset:]
    if limit is not None:
        repositories = repositories[:limit]

    return repositories


def scan_repository(
    client: GitHubClient,
    repo: ValidationRepository,
    validation_run_id: str,
    budget: ValidationBudget,
) -> ValidationResult:
    """Scan a single repository.

    Args:
        client: GitHub API client
        repo: Repository to scan
        validation_run_id: Validation run identifier
        budget: Resource budget

    Returns:
        ValidationResult with scan statistics and findings
    """
    result = ValidationResult(
        repository=f"{repo.owner}/{repo.repo}",
        validation_run_id=validation_run_id,
        scan_status="RUNNING",
    )

    try:
        # Create scan configuration
        config = ScanConfig(
            owner=repo.owner,
            repo=repo.repo,
            max_commits=budget.max_commits_per_repository,
            max_files_per_commit=budget.max_files_per_commit,
            max_file_size=budget.max_file_size,
        )

        # Run scanner
        logger.info(f"Scanning {repo.owner}/{repo.repo}...")
        scanner = RepositoryScanner(client)
        scan_run, findings, statistics = scanner.scan_repository(config)

        result.finished_at = datetime.now()
        result.scan_status = scan_run.status.value.upper()

        # Copy statistics
        result.commits_discovered = statistics.commits_discovered
        result.commits_processed = statistics.commits_processed
        result.commits_skipped = statistics.commits_skipped

        result.files_seen = statistics.files_seen
        result.files_scanned = statistics.files_scanned
        result.files_skipped = statistics.files_skipped

        result.patches_available = statistics.patches_available
        result.patches_missing = statistics.patches_missing

        result.full_file_escalations = statistics.full_file_escalations
        result.full_file_skipped = statistics.full_file_skipped

        result.candidates_extracted = statistics.candidates_extracted
        result.candidates_rejected = statistics.candidates_rejected
        result.candidates_scored = statistics.candidates_scored

        result.high_findings = statistics.high_findings
        result.medium_findings = statistics.medium_findings
        result.low_findings = statistics.low_findings

        # Copy error counts
        result.errors = dict(statistics.errors)

        # Calculate duration
        if result.finished_at:
            result.duration_seconds = (result.finished_at - result.started_at).total_seconds()

        # Create finding summaries (NO RAW CREDENTIAL VALUES)
        for finding in findings:
            summary = FindingSummary(
                repository=f"{repo.owner}/{repo.repo}",
                commit_sha=finding.commit_sha,
                commit_timestamp=finding.commit_timestamp,
                file_path=finding.file_path,
                line_start=finding.line_start,
                line_end=finding.line_end,
                provider=finding.provider,
                secret_type=finding.secret_type,
                score=finding.score,
                level=finding.level,
                positive_evidence=finding.positive_evidence,
                discovery_method=finding.discovery_method,
            )
            result.findings.append(summary)

        logger.info(
            f"Completed {repo.owner}/{repo.repo}: "
            f"{result.commits_processed} commits, "
            f"{result.candidates_extracted} candidates, "
            f"{len(result.findings)} findings"
        )

    except Exception as e:
        logger.error(f"Error scanning {repo.owner}/{repo.repo}: {e}", exc_info=True)
        result.scan_status = "FAILED"
        result.finished_at = datetime.now()
        if result.finished_at:
            result.duration_seconds = (result.finished_at - result.started_at).total_seconds()

    return result


def save_result(result: ValidationResult):
    """Save validation result to file.

    Args:
        result: ValidationResult to save
    """
    results_dir = project_root / "validation" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    # Sanitize repository name for filename
    repo_name = result.repository.replace("/", "_")
    filename = f"{result.validation_run_id}_{repo_name}.json"
    filepath = results_dir / filename

    # Convert to dict (simplified serialization)
    result_dict = {
        "repository": result.repository,
        "validation_run_id": result.validation_run_id,
        "scan_status": result.scan_status,
        "started_at": result.started_at.isoformat() if result.started_at else None,
        "finished_at": result.finished_at.isoformat() if result.finished_at else None,
        "duration_seconds": result.duration_seconds,
        "commits_discovered": result.commits_discovered,
        "commits_processed": result.commits_processed,
        "commits_skipped": result.commits_skipped,
        "files_seen": result.files_seen,
        "files_scanned": result.files_scanned,
        "files_skipped": result.files_skipped,
        "patches_available": result.patches_available,
        "patches_missing": result.patches_missing,
        "full_file_escalations": result.full_file_escalations,
        "full_file_skipped": result.full_file_skipped,
        "candidates_extracted": result.candidates_extracted,
        "candidates_rejected": result.candidates_rejected,
        "candidates_scored": result.candidates_scored,
        "high_findings": result.high_findings,
        "medium_findings": result.medium_findings,
        "low_findings": result.low_findings,
        "errors": result.errors,
        "detector_version": result.detector_version,
        "scorer_version": result.scorer_version,
        "findings": [
            {
                "repository": f.repository,
                "commit_sha": f.commit_sha,
                "commit_timestamp": f.commit_timestamp.isoformat(),
                "file_path": f.file_path,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "provider": f.provider,
                "secret_type": f.secret_type,
                "score": f.score,
                "level": f.level,
                "positive_evidence": f.positive_evidence,
                "discovery_method": f.discovery_method,
            }
            for f in result.findings
        ],
    }

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(result_dict, f, indent=2)

    logger.info(f"Saved result to {filepath}")


def save_run_metadata(run: ValidationRun, results: list[ValidationResult]):
    """Save validation run metadata.

    Args:
        run: ValidationRun metadata
        results: List of ValidationResult objects
    """
    results_dir = project_root / "validation" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    filepath = results_dir / f"{run.run_id}_metadata.json"

    run_dict = {
        "run_id": run.run_id,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "repository_count": run.repository_count,
        "completed_count": run.completed_count,
        "partial_count": run.partial_count,
        "failed_count": run.failed_count,
        "total_requests": run.total_requests,
        "rate_limit_events": run.rate_limit_events,
        "scanner_version": run.scanner_version,
        "detector_version": run.detector_version,
        "scorer_version": run.scorer_version,
        "github_client_version": run.github_client_version,
        "budget": {
            "max_repositories": run.budget.max_repositories,
            "max_commits_per_repository": run.budget.max_commits_per_repository,
            "max_files_per_commit": run.budget.max_files_per_commit,
            "max_file_size": run.budget.max_file_size,
            "max_total_requests": run.budget.max_total_requests,
            "max_runtime_per_repository": run.budget.max_runtime_per_repository,
        },
        "repositories": [
            {
                "repository": r.repository,
                "status": r.scan_status,
                "commits_processed": r.commits_processed,
                "findings": len(r.findings),
                "high": r.high_findings,
                "medium": r.medium_findings,
                "low": r.low_findings,
            }
            for r in results
        ],
    }

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(run_dict, f, indent=2)

    logger.info(f"Saved run metadata to {filepath}")


def print_summary(run: ValidationRun, results: list[ValidationResult]):
    """Print validation run summary.

    Args:
        run: ValidationRun metadata
        results: List of ValidationResult objects
    """
    print()
    print("=" * 80)
    print("VALIDATION RUN SUMMARY")
    print("=" * 80)
    print()
    print(f"Run ID: {run.run_id}")
    print(f"Started: {run.started_at}")
    print(f"Finished: {run.finished_at}")
    print()
    print("Repositories:")
    print(f"  Total: {run.repository_count}")
    print(f"  Completed: {run.completed_count}")
    print(f"  Partial: {run.partial_count}")
    print(f"  Failed: {run.failed_count}")

    # List NOT_STARTED repositories if any
    not_started = [r for r in results if r.scan_status == "NOT_STARTED"]
    if not_started:
        print(f"  NOT_STARTED: {len(not_started)}")
        print("    Repositories not scanned due to budget exhaustion:")
        for r in not_started:
            print(f"      - {r.repository}")
    print()

    # Aggregate statistics
    total_commits = sum(r.commits_processed for r in results)
    total_files = sum(r.files_scanned for r in results)
    total_candidates = sum(r.candidates_extracted for r in results)
    total_findings = sum(len(r.findings) for r in results)
    total_high = sum(r.high_findings for r in results)
    total_medium = sum(r.medium_findings for r in results)
    total_low = sum(r.low_findings for r in results)

    print("Scan Volume:")
    print(f"  Commits processed: {total_commits:,}")
    print(f"  Files scanned: {total_files:,}")
    print(f"  Candidates extracted: {total_candidates:,}")
    print()
    print("Findings:")
    print(f"  Total: {total_findings}")
    print(f"  HIGH: {total_high}")
    print(f"  MEDIUM: {total_medium}")
    print(f"  LOW: {total_low}")
    print()
    print(f"Results saved to: validation/results/{run.run_id}_*")
    print("=" * 80)
    print()


def main(argv=None):
    """Run validation.

    Args:
        argv: Command-line arguments (defaults to sys.argv[1:])
    """
    parser = argparse.ArgumentParser(description="Run controlled real-world validation")
    parser.add_argument("--limit", type=int, help="Limit to first N repositories")
    parser.add_argument(
        "--offset", type=int, default=0, help="Skip first N repositories (for batching)"
    )
    parser.add_argument("--since", help="Scan commits after this ISO 8601 timestamp")
    parser.add_argument("--until", help="Scan commits before this ISO 8601 timestamp")
    parser.add_argument(
        "--max-commits", type=int, default=100, help="Maximum commits per repository"
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=1000,
        help="Maximum total GitHub API requests (default: 1000)",
    )
    parser.add_argument(
        "--max-requests-per-repo",
        type=int,
        help="Maximum requests per repository (optional)",
    )
    parser.add_argument(
        "--rate-limit-reserve",
        type=int,
        default=500,
        help="Reserve N requests for safety (default: 500)",
    )
    parser.add_argument("--run-id", help="Custom validation run ID")

    args = parser.parse_args(argv)

    # Get GitHub token
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("ERROR: GITHUB_TOKEN environment variable not set")
        print("A GitHub personal access token is required for validation.")
        sys.exit(1)

    # Create client to read current rate limit
    temp_client = GitHubClient(token=token)
    current_rate_limit = temp_client.rate_limit

    # Calculate effective budget with rate limit reserve
    if current_rate_limit and current_rate_limit.remaining is not None:
        effective_max = apply_rate_limit_reserve(
            configured_max=args.max_requests,
            rate_limit_remaining=current_rate_limit.remaining,
            reserve=args.rate_limit_reserve,
        )

        if effective_max < args.max_requests:
            print(f"Budget capped by rate limit: {effective_max} requests")
            print(f"  Configured max: {args.max_requests}")
            print(f"  Rate limit remaining: {current_rate_limit.remaining}")
            print(f"  Reserve: {args.rate_limit_reserve}")
            remaining = current_rate_limit.remaining
            reserve = args.rate_limit_reserve
            print(f"  Effective: {effective_max} = {remaining} - {reserve}")
        else:
            print(f"Budget: {effective_max} requests (configured max)")
    else:
        effective_max = args.max_requests
        print(f"Budget: {effective_max} requests (rate limit unknown)")

    # Create request budget
    request_budget = RequestBudget(
        max_requests=effective_max, max_requests_per_repo=args.max_requests_per_repo
    )

    # Load repositories
    try:
        repositories = load_repositories(limit=args.limit, offset=args.offset)
    except FileNotFoundError as e:
        print(f"ERROR: {e}")
        sys.exit(1)

    if not repositories:
        print("ERROR: No repositories to scan")
        sys.exit(1)

    # Create validation run
    run_id = args.run_id or f"validation-run-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}"

    budget = ValidationBudget(
        max_repositories=args.limit,
        max_commits_per_repository=args.max_commits,
        max_total_requests=effective_max,
    )

    run = ValidationRun(
        run_id=run_id, started_at=datetime.now(), repository_count=len(repositories), budget=budget
    )

    print()
    print("=" * 80)
    print("CONTROLLED REAL-WORLD VALIDATION")
    print("=" * 80)
    print()
    print(f"Run ID: {run_id}")
    print(f"Repositories: {len(repositories)}")
    print(f"Max commits per repository: {budget.max_commits_per_repository}")
    print(f"Request budget: {request_budget.max_requests}")
    if request_budget.max_requests_per_repo:
        print(f"Per-repository budget: {request_budget.max_requests_per_repo}")
    print()
    print("SAFETY:")
    print("  - Explicit repository allowlist (no auto-discovery)")
    print("  - No credential testing")
    print("  - No raw credential storage for third-party repos")
    print("  - Respects resource budgets and rate limits")
    print()
    print("=" * 80)
    print()

    # Scan repositories
    results = []

    with GitHubClient(token=token, budget=request_budget) as client:
        for i, repo in enumerate(repositories, 1):
            print(f"[{i}/{len(repositories)}] Scanning {repo.owner}/{repo.repo}...")

            result = scan_repository(client, repo, run_id, budget)
            results.append(result)

            # Save result immediately
            save_result(result)

            # Update run counts
            if result.scan_status == "COMPLETED":
                run.completed_count += 1
            elif result.scan_status in ("PARTIAL", "BUDGET_EXHAUSTED"):
                run.partial_count += 1
            else:
                run.failed_count += 1

            # Check if global budget exhausted
            if request_budget.get_remaining() == 0:
                print(f"\nGlobal request budget exhausted after {i} repositories")
                print(f"Marking remaining {len(repositories) - i} repositories as NOT_STARTED")

                # Mark remaining repositories as NOT_STARTED
                for remaining_repo in repositories[i:]:
                    not_started_result = ValidationResult(
                        repository=f"{remaining_repo.owner}/{remaining_repo.repo}",
                        validation_run_id=run_id,
                        scan_status="NOT_STARTED",
                        started_at=datetime.now(),
                        finished_at=datetime.now(),
                        duration_seconds=0.0,
                    )
                    results.append(not_started_result)
                    save_result(not_started_result)

                break

    run.finished_at = datetime.now()

    # Save run metadata
    save_run_metadata(run, results)

    # Print summary
    print_summary(run, results)


if __name__ == "__main__":
    main()
