"""Local scan driver for seeded repository.

Scans the seeded repository using LocalGitSource and the same scanner
as the GitHub REST path, producing normalized findings for evaluation.
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from app.scanner import RepositoryScanner, ScanConfig  # noqa: E402
from app.sources.local_git import LocalGitSource  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Scan local Git repository")
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test"),
        help="Path to seeded repository",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Output directory (default: data/seeded_runs/<timestamp>)",
    )
    args = parser.parse_args()

    # Validate repository
    if not args.repo_dir.exists():
        print(f"ERROR: Repository not found: {args.repo_dir}")
        return 1

    # Set output directory
    if args.out:
        output_dir = args.out
    else:
        timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        output_dir = Path(__file__).parent.parent.parent / "data" / "seeded_runs" / timestamp

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Repository: {args.repo_dir}")
    print(f"Output: {output_dir}")

    # Create local Git source
    source = LocalGitSource(args.repo_dir)

    # Create scanner config (scan all refs)
    config = ScanConfig(
        owner="local",
        repo=str(args.repo_dir.name),
        ref="--all",
        max_commits=10000,
        max_files_per_commit=100,
        max_file_size=1_000_000,
    )

    # Run scanner
    print("\nScanning...")
    start_time = time.time()

    scanner = RepositoryScanner(source)
    scan_run, findings = scanner.scan_repository(config)

    total_seconds = time.time() - start_time

    # Get statistics from findings
    commits_discovered = len(set(f.commit_sha for f in findings))
    high_count = sum(1 for f in findings if f.level.upper() == "HIGH")
    medium_count = sum(1 for f in findings if f.level.upper() == "MEDIUM")
    low_count = sum(1 for f in findings if f.level.upper() == "LOW")

    print(f"\nScan completed: {scan_run.status.value}")
    print(f"Total time: {total_seconds:.2f}s")
    print(f"Findings: {high_count} high, {medium_count} medium, {low_count} low")

    # Normalize findings (no values)
    normalized_findings = []
    for finding in findings:
        normalized_findings.append(
            {
                "commit_sha": finding.commit_sha,
                "path": finding.file_path,
                "previous_path": finding.previous_file_path,
                "line_start": finding.line_start,
                "line_end": finding.line_end,
                "level": finding.level,
                "score": finding.score,
            }
        )

    # Write findings
    findings_file = output_dir / "findings.json"
    findings_file.write_text(json.dumps(normalized_findings, indent=2))
    print(f"\nWrote {len(normalized_findings)} findings to {findings_file}")

    # Write summary
    summary = {
        "repository": str(args.repo_dir),
        "scan_status": scan_run.status.value,
        "started_at": scan_run.started_at.isoformat(),
        "finished_at": scan_run.finished_at.isoformat() if scan_run.finished_at else None,
        "total_seconds": total_seconds,
        "commits_with_findings": commits_discovered,
        "total_findings": len(findings),
        "high_findings": high_count,
        "medium_findings": medium_count,
        "low_findings": low_count,
        "seconds_per_commit": total_seconds / commits_discovered if commits_discovered > 0 else 0,
    }

    summary_file = output_dir / "run_summary.json"
    summary_file.write_text(json.dumps(summary, indent=2))
    print(f"Wrote summary to {summary_file}")

    return 0


if __name__ == "__main__":
    exit(main())
