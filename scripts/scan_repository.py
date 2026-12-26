"""Repository scanner CLI.

Usage:
    python scripts/scan_repository.py owner/repository [options]

Options:
    --ref BRANCH          Git reference (branch/tag/SHA)
    --since TIMESTAMP     Scan commits after this ISO 8601 timestamp
    --until TIMESTAMP     Scan commits before this ISO 8601 timestamp
    --max-commits N       Maximum commits to scan (default: 100)
    --max-file-size N     Maximum file size in bytes (default: 1000000)

Environment:
    GITHUB_TOKEN - GitHub personal access token (required for private repos)
"""

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import quote

# Add project root to path for direct script execution
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github import GitHubClient  # noqa: E402
from app.scanner import RepositoryScanner, ScanConfig, ScanStatus  # noqa: E402


def build_github_url(
    owner: str,
    repo: str,
    commit_sha: str,
    file_path: str,
    line_start: int | None,
    line_end: int | None,
) -> str:
    """Build GitHub URL with line anchors.

    Args:
        owner: Repository owner
        repo: Repository name
        commit_sha: Commit SHA
        file_path: File path (will be URL-encoded)
        line_start: Starting line number (optional)
        line_end: Ending line number (optional)

    Returns:
        GitHub URL
    """
    # URL-encode the file path (handles spaces, unicode, special chars)
    encoded_path = quote(file_path, safe="/")

    base_url = f"https://github.com/{owner}/{repo}/blob/{commit_sha}/{encoded_path}"

    # Only add line anchor if line numbers are available
    if line_start is not None:
        if line_end is not None and line_end != line_start:
            base_url += f"#L{line_start}-L{line_end}"
        else:
            base_url += f"#L{line_start}"

    return base_url


def main():
    """Run repository scan from CLI."""
    parser = argparse.ArgumentParser(description="Scan GitHub repository for potential secrets")
    parser.add_argument("repository", help="Repository in format owner/repo")
    parser.add_argument("--ref", help="Git reference (branch/tag/SHA)")
    parser.add_argument("--since", help="Scan commits after this ISO 8601 timestamp")
    parser.add_argument("--until", help="Scan commits before this ISO 8601 timestamp")
    parser.add_argument("--max-commits", type=int, default=100, help="Maximum commits to scan")
    parser.add_argument(
        "--max-file-size", type=int, default=1000000, help="Maximum file size in bytes"
    )

    args = parser.parse_args()

    # Parse repository
    try:
        owner, repo = args.repository.split("/")
    except ValueError:
        print(f"Error: Invalid repository format '{args.repository}'")
        print("Expected format: owner/repository")
        sys.exit(1)

    # Get token
    token = os.getenv("GITHUB_TOKEN")
    if token:
        print("Using GITHUB_TOKEN from environment")
    else:
        print("No GITHUB_TOKEN found - accessing public API (lower rate limits)")

    print()
    print("=" * 80)
    print(f"GitHub Secret Scanner: {owner}/{repo}")
    print("=" * 80)
    print()

    # Create configuration
    config = ScanConfig(
        owner=owner,
        repo=repo,
        ref=args.ref,
        since=args.since,
        until=args.until,
        max_commits=args.max_commits,
        max_file_size=args.max_file_size,
    )

    print("Scan Configuration:")
    print("-" * 80)
    print(f"  Repository: {owner}/{repo}")
    if config.ref:
        print(f"  Reference: {config.ref}")
    if config.since:
        print(f"  Since: {config.since}")
    if config.until:
        print(f"  Until: {config.until}")
    print(f"  Max Commits: {config.max_commits}")
    print(f"  Max File Size: {config.max_file_size:,} bytes")
    print()

    # Run scan
    try:
        with GitHubClient(token=token) as client:
            scanner = RepositoryScanner(client)

            print("Scanning...")
            print()

            scan_run, findings, statistics = scanner.scan_repository(config)

            # Print summary
            print("=" * 80)
            print("SCAN SUMMARY")
            print("=" * 80)
            print()
            print(f"Status: {scan_run.status.value.upper()}")
            duration = (scan_run.finished_at - scan_run.started_at).total_seconds()
            print(f"Duration: {duration:.2f} seconds")
            print()

            # Get statistics from scan (would need to modify scanner to return stats)
            # For now, compute from findings
            print("Findings by Risk Level:")
            print("-" * 80)
            high_count = sum(1 for f in findings if f.level == "HIGH")
            medium_count = sum(1 for f in findings if f.level == "MEDIUM")
            low_count = sum(1 for f in findings if f.level == "LOW")

            print(f"  HIGH:   {high_count}")
            print(f"  MEDIUM: {medium_count}")
            print(f"  LOW:    {low_count}")
            print(f"  TOTAL:  {len(findings)}")
            print()

            # Print findings
            if findings:
                print("=" * 80)
                print("FINDINGS")
                print("=" * 80)
                print()

                # Sort by level (HIGH first)
                level_priority = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
                sorted_findings = sorted(
                    findings,
                    key=lambda f: (level_priority.get(f.level, 3), f.score),
                    reverse=True,
                )

                for i, finding in enumerate(sorted_findings, 1):
                    print(f"Finding {i}:")
                    print("-" * 80)
                    print(f"  Level: {finding.level} (score: {finding.score:.1f})")
                    print(f"  Repository: {finding.repository}")
                    print(f"  Commit: {finding.commit_sha[:8]}")
                    print(f"  File: {finding.file_path}")

                    if finding.previous_file_path:
                        print(f"  Previous File: {finding.previous_file_path}")

                    if finding.line_start:
                        if finding.line_end and finding.line_end != finding.line_start:
                            print(f"  Lines: {finding.line_start}-{finding.line_end}")
                        else:
                            print(f"  Line: {finding.line_start}")

                    if finding.provider:
                        print(f"  Provider: {finding.provider}")
                    if finding.secret_type:
                        print(f"  Type: {finding.secret_type}")

                    print(f"  Discovery: {finding.discovery_method}")

                    if finding.positive_evidence:
                        print("  Evidence:")
                        for evidence in finding.positive_evidence[:3]:  # Show first 3
                            print(f"    - {evidence}")

                    # Build GitHub URL
                    url = build_github_url(
                        owner,
                        repo,
                        finding.commit_sha,
                        finding.file_path,
                        finding.line_start,
                        finding.line_end,
                    )
                    print(f"  URL: {url}")
                    print()
            else:
                print("No findings detected.")
                print()

            # Print final status
            print("=" * 80)
            if scan_run.status == ScanStatus.COMPLETED:
                print("Scan completed successfully.")
            elif scan_run.status == ScanStatus.PARTIAL:
                print("Scan completed with errors (partial results).")
            elif scan_run.status == ScanStatus.FAILED:
                print("Scan failed.")
            print("=" * 80)

            # Exit code based on findings
            if high_count > 0:
                sys.exit(2)  # HIGH findings
            elif medium_count > 0:
                sys.exit(1)  # MEDIUM findings
            else:
                sys.exit(0)  # No significant findings

    except Exception as e:
        print()
        print("=" * 80)
        print("ERROR")
        print("=" * 80)
        print(f"Type: {type(e).__name__}")
        print(f"Message: {e}")
        print()
        print("Note: GITHUB_TOKEN is never printed for security")
        sys.exit(1)


if __name__ == "__main__":
    main()
