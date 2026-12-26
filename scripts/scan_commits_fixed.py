#!/usr/bin/env python3
"""V5.2 + V5.3 Integrated: FIXED version that actually works.

This version properly handles the GitHub API tuple response and includes better error handling.
"""

import argparse
import os
import sys
import time
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

import httpx

from app.detection.pipeline import analyze_content
from app.github.multi_account import MultiAccountClient
from app.github.transport import GuardTransport

# Commit search keywords
COMMIT_KEYWORDS = [
    "remove api key",
    "remove secret",
    "accidentally committed",
    "leaked key",
    "exposed secret",
]


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="Experimental GitHub commit-message search")
    parser.add_argument("--hours", type=int, default=72, help="Search last N hours (default: 72)")
    parser.add_argument(
        "--max-results", type=int, default=30, help="Max results per keyword (default: 30)"
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Deprecated and refused: public commit searches cannot verify credentials",
    )
    parser.add_argument("--db", type=str, default="data/CodeSentry.db", help="Database path")
    args = parser.parse_args()
    if args.verify:
        parser.error(
            "provider verification is disabled for public commit searches; "
            "owner authorization is not available"
        )
    return args


def main():
    """Main entry point."""
    args = parse_args()

    print("=" * 100)
    print("V5.2 + V5.3 Integrated: Commit Message Search (FIXED)")
    print("=" * 100)
    # Show configured accounts
    usernames = os.environ.get("GITHUB_USERNAMES", os.environ.get("GITHUB_USERNAME", "Unknown"))
    tokens_count = len(
        os.environ.get("GITHUB_TOKENS", os.environ.get("GITHUB_TOKEN", "")).split(",")
    )
    print(f"Accounts: {usernames} ({tokens_count} token(s))")
    print(f"Time: {datetime.now(UTC).strftime('%Y-%m-%d %H:%M:%S')} UTC")
    print(f"Search Period: Last {args.hours} hours")
    print(f"Keywords: {len(COMMIT_KEYWORDS)}")
    print("=" * 100)
    print()

    # Calculate search window
    since = (datetime.now(UTC) - timedelta(hours=args.hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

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
        "total_commits_found": 0,
        "commits_analyzed": 0,
        "findings": 0,
        "high_findings": 0,
        "medium_findings": 0,
    }

    all_findings = []
    seen_commits = set()

    print(f"Searching GitHub commits since {since}...")
    print()

    # Search for each keyword
    for keyword_idx, keyword in enumerate(COMMIT_KEYWORDS, 1):
        print(f"[{keyword_idx}/{len(COMMIT_KEYWORDS)}] Searching: '{keyword}'", end="", flush=True)

        try:
            # Build query
            query = f"{keyword} committer-date:>={since}"
            encoded_query = urllib.parse.quote(query)
            url = f"/search/commits?q={encoded_query}&per_page={args.max_results}&sort=committer-date&order=desc"

            # Make API request - FIXED: handle tuple response
            try:
                response_data, headers = client._request("GET", url)
                response = response_data  # Extract JSON from tuple
            except Exception as e:
                print(f" - ERROR: {str(e)[:60]}")
                time.sleep(5)  # Wait before next keyword
                continue

            if not response or "items" not in response:
                print(" - No results")
                continue

            commits = response["items"]
            total_count = response.get("total_count", 0)
            stats["total_commits_found"] += len(commits)

            print(f" - Found {len(commits)} commits (total: {total_count})")

            # Process each commit
            for commit_data in commits:
                commit_sha = commit_data.get("sha", "")
                if commit_sha in seen_commits:
                    continue
                seen_commits.add(commit_sha)

                repo_name = commit_data.get("repository", {}).get("full_name", "")
                commit_url = commit_data.get("html_url", "")
                commit_message = (
                    commit_data.get("commit", {}).get("message", "").split("\n")[0][:60]
                )

                # Get commit details
                try:
                    commit_api_url = commit_data.get("url", "")
                    if not commit_api_url:
                        continue

                    api_path = commit_api_url.replace("https://api.github.com", "")

                    # FIXED: handle tuple response
                    commit_detail_data, headers = client._request("GET", api_path)
                    commit_detail = commit_detail_data

                    if not commit_detail or "files" not in commit_detail:
                        continue

                    stats["commits_analyzed"] += 1

                    # Scan each file in commit
                    for file in commit_detail["files"]:
                        if "patch" not in file or not file["patch"]:
                            continue

                        patch = file["patch"]
                        filename = file.get("filename", "unknown")

                        # Analyze for secrets
                        try:
                            results = analyze_content(patch, filename)

                            for result in results:
                                if not result.survived_filtering or result.score is None:
                                    continue

                                level = result.score.level.upper()

                                # Only report MEDIUM and HIGH
                                if level not in ["HIGH", "MEDIUM"]:
                                    continue

                                # Get provider
                                provider = "Unknown"
                                if result.features and result.features.provider_features:
                                    matches = result.features.provider_features.provider_matches
                                    if matches:
                                        provider = matches[0].provider

                                stats["findings"] += 1
                                if level == "HIGH":
                                    stats["high_findings"] += 1
                                else:
                                    stats["medium_findings"] += 1

                                # Store finding
                                finding = {
                                    "repo": repo_name,
                                    "commit_sha": commit_sha[:7],
                                    "commit_url": commit_url,
                                    "file": filename,
                                    "provider": provider,
                                    "level": level,
                                    "score": result.score.score,
                                    "message": commit_message,
                                }
                                all_findings.append(finding)

                        except Exception:
                            # Skip this file on analysis error
                            continue

                except Exception:
                    # Skip this commit on error
                    continue

            # Rate limit: wait between keywords
            time.sleep(3)

        except Exception as e:
            print(f" - ERROR: {str(e)[:60]}")
            time.sleep(5)
            continue

    print()
    print("=" * 100)
    print("SCAN COMPLETE")
    print("=" * 100)
    print(f"Total commits found: {stats['total_commits_found']}")
    print(f"Commits analyzed: {stats['commits_analyzed']}")
    print(f"Total findings: {stats['findings']}")
    print(f"  HIGH: {stats['high_findings']}")
    print(f"  MEDIUM: {stats['medium_findings']}")
    print()

    # Display findings
    if all_findings:
        print("=" * 100)
        print("FINDINGS WITH COMMIT URLS")
        print("=" * 100)
        print()

        for idx, finding in enumerate(all_findings, 1):
            print(f"[{idx}] {finding['repo']} - {finding['provider']} ({finding['level']})")
            print(f"    Score: {finding['score']:.2f}")
            print(f"    File: {finding['file']}")
            print(f"    Message: {finding['message']}")
            print(f"    Commit: {finding['commit_url']}")
            print()
    else:
        print("No HIGH or MEDIUM findings detected.")

    print("=" * 100)
    return 0 if stats["findings"] == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")
        sys.exit(130)
    except Exception as e:
        print(f"\n\nERROR: {e}")
        import traceback

        traceback.print_exc()
        sys.exit(1)
