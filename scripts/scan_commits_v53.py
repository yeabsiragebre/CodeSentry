#!/usr/bin/env python3
"""Search GitHub commits by message keywords.

This public commit-search workflow must not authenticate credentials found in
unrelated repositories. The legacy --verify option is rejected; live provider
verification is disabled until a per-credential owner-authorization workflow exists.

Usage:
    python scripts/scan_commits_v53.py --hours 72
"""

import argparse
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

import httpx

from app.detection.pipeline import analyze_content
from app.github.multi_account import MultiAccountClient
from app.github.transport import GuardTransport
from app.monitor.commit_search import COMMIT_SEARCH_KEYWORDS
from app.storage.db import connect, migrate

# These phrases discover commits; detection happens against returned patches.
COMMIT_KEYWORDS = COMMIT_SEARCH_KEYWORDS


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Search GitHub commits by message keywords (provider verification disabled)"
    )

    parser.add_argument(
        "--hours", type=int, default=72, help="Search commits from last N hours (default: 72)"
    )
    parser.add_argument(
        "--max-commits-per-keyword",
        type=int,
        default=50,
        help="Max commits to check per keyword (default: 50)",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Deprecated and refused: public commit search cannot verify credentials",
    )
    parser.add_argument(
        "--verify-all-levels", action="store_true", help="Deprecated and refused with --verify"
    )
    parser.add_argument("--db", type=str, default="data/CodeSentry.db", help="Database path")
    parser.add_argument(
        "--max-pages", type=int, default=3, help="Max pages per keyword search (default: 3)"
    )

    args = parser.parse_args()
    if args.verify or args.verify_all_levels:
        parser.error(
            "provider verification is disabled for public commit searches; "
            "only an owner-authorized verification workflow may test credentials"
        )
    return args


def main():
    """Main entry point."""
    args = parse_args()

    print("=" * 100)
    print("CodeSentry - V5.2 + V5.3 Integrated Commit Search")
    print("=" * 100)
    # Show configured accounts
    usernames = os.environ.get("GITHUB_USERNAMES", os.environ.get("GITHUB_USERNAME", "Unknown"))
    tokens_count = len(
        os.environ.get("GITHUB_TOKENS", os.environ.get("GITHUB_TOKEN", "")).split(",")
    )
    print(f"Accounts: {usernames} ({tokens_count} token(s))")
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Search Period: Last {args.hours} hours")
    print("Provider verification: disabled")
    print("=" * 100)
    print()

    # Calculate search window
    since = (datetime.now(UTC) - timedelta(hours=args.hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Set up database
    conn = connect(args.db)
    migrate(conn)
    # Set up GitHub client (multi-account with automatic rotation)
    inner_transport = httpx.HTTPTransport()
    transport_stack = GuardTransport(inner_transport)
    client = MultiAccountClient(transport=transport_stack, sleep=time.sleep)

    # Verify at least one token is configured
    if client.total_accounts() == 0:
        print(
            "ERROR: No GitHub tokens configured. Set GITHUB_TOKENS or GITHUB_TOKEN.",
            file=sys.stderr,
        )
        sys.exit(1)

    # Track statistics
    stats = {
        "commits_searched": 0,
        "commits_scanned": 0,
        "findings": 0,
    }

    seen_commits = set()
    all_findings = []

    print(f"Searching GitHub commits with {len(COMMIT_KEYWORDS)} keywords...")
    print(f"Time window: commits since {since}")
    print()

    # Search for each keyword
    for keyword_idx, keyword in enumerate(COMMIT_KEYWORDS, 1):
        print(f"[{keyword_idx}/{len(COMMIT_KEYWORDS)}] Searching: '{keyword}'")

        try:
            # Search commits by message
            import urllib.parse

            query = f"{keyword} committer-date:>={since}"
            encoded_query = urllib.parse.quote(query)

            for page in range(1, args.max_pages + 1):
                try:
                    # Use GitHub commit search API with proper encoding
                    url = f"/search/commits?q={encoded_query}&per_page=30&page={page}&sort=committer-date&order=desc"
                    # _request returns (response_json, headers) tuple
                    response_data, headers = client._request("GET", url)
                    response = response_data  # Extract just the JSON

                    if not response or "items" not in response:
                        break

                    commits = response["items"]
                    if not commits:
                        break

                    stats["commits_searched"] += len(commits)

                    # Process each commit
                    for commit_data in commits:
                        commit_url = commit_data.get("html_url", "")
                        commit_sha = commit_data.get("sha", "")
                        repo_name = commit_data.get("repository", {}).get("full_name", "")

                        # Skip if already seen
                        if commit_sha in seen_commits:
                            continue
                        seen_commits.add(commit_sha)

                        # Get commit details
                        try:
                            commit_api_url = commit_data.get("url", "")
                            if not commit_api_url:
                                continue

                            # Extract API path from full URL
                            api_path = commit_api_url.replace("https://api.github.com", "")
                            # _request returns (response_json, headers) tuple
                            commit_detail_data, headers = client._request("GET", api_path)
                            commit_detail = commit_detail_data  # Extract just the JSON

                            if not commit_detail or "files" not in commit_detail:
                                continue

                            stats["commits_scanned"] += 1

                            # Scan each file in the commit
                            for file in commit_detail["files"]:
                                if "patch" not in file or not file["patch"]:
                                    continue

                                patch = file["patch"]
                                filename = file.get("filename", "unknown")

                                # Analyze patch content for secrets
                                results = analyze_content(patch, filename)

                                for result in results:
                                    if not result.survived_filtering or result.score is None:
                                        continue

                                    # Get provider from features
                                    provider = None
                                    if result.features and result.features.provider_features:
                                        matches = result.features.provider_features.provider_matches
                                        if matches:
                                            provider = matches[0].provider

                                    level = result.score.level.upper()

                                    # Only show MEDIUM and HIGH findings
                                    if level not in ["HIGH", "MEDIUM"]:
                                        continue

                                    stats["findings"] += 1

                                    # Store finding details
                                    finding_info = {
                                        "repo": repo_name,
                                        "commit_sha": commit_sha,
                                        "commit_url": commit_url,
                                        "file": filename,
                                        "provider": provider or "Unknown",
                                        "level": level,
                                        "score": result.score.score,
                                        "variable": result.candidate.variable_name,
                                    }
                                    all_findings.append(finding_info)

                        except Exception:
                            # Skip this commit on error
                            continue

                    # Rate limit pause between pages
                    time.sleep(2)

                except Exception as e:
                    print(f"  Error on page {page}: {e}")
                    break

            print(f"  Found: {stats['findings']} total findings so far")

            # Rate limit pause between keywords
            time.sleep(3)

        except Exception as e:
            print(f"  Error searching keyword '{keyword}': {e}")
            continue

    print()
    print("=" * 100)
    print("SCAN COMPLETE")
    print("=" * 100)
    print(f"Commits searched: {stats['commits_searched']}")
    print(f"Commits scanned: {stats['commits_scanned']}")
    print(f"Findings: {stats['findings']}")
    print()

    # Show findings
    if all_findings:
        print("=" * 100)
        print("FINDINGS WITH COMMIT URLS")
        print("=" * 100)
        print()

        for idx, finding in enumerate(all_findings, 1):
            color_code = (
                "\033[91m" if finding["level"] == "HIGH" else "\033[93m"
            )  # Red for HIGH, Yellow for MEDIUM
            reset_code = "\033[0m"

            print(
                f"{color_code}[{idx}] {finding['repo']} - {finding['provider']} API Key ({finding['level']}){reset_code}"
            )
            print(f"    Score: {finding['score']:.2f}")
            print(f"    File: {finding['file']}")
            if finding["variable"]:
                print(f"    Variable: {finding['variable']}")
            print(f"    Commit: {finding['commit_url']}")
            print()

    # Final summary
    print()
    print("=" * 100)
    print("FINAL SUMMARY")
    print("=" * 100)
    print(f"Keywords searched: {len(COMMIT_KEYWORDS)}")
    print(f"Commits examined: {stats['commits_searched']}")
    print(f"Commits scanned: {stats['commits_scanned']}")
    print(f"Total findings: {stats['findings']}")
    print("=" * 100)

    conn.close()

    return 0 if stats["findings"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
