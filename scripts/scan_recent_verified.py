#!/usr/bin/env python3
"""Legacy alias for recent public scans; provider verification is disabled.

This script does not perform provider verification. Credentials found during
public discovery must not be sent to provider APIs.

Usage:
    python scripts/scan_recent_verified.py --hours 24 --max-repos 5

Exit codes per D9:
    0: Success (COMPLETED)
    1: Partial success (PARTIAL)
    2: Failed (FAILED)
    4: Authentication error (401)
    5: Rate limit exhausted before run
    6: Other error
"""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github.budget import RequestBudget
from app.github.multi_account import MultiAccountClient
from app.github.transport import GuardTransport
from app.monitor.discovery import Config
from app.monitor.runner import run_scan_recent
from app.storage.db import connect, migrate
from app.storage.store import Store


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Scan recently-pushed GitHub repositories with credential verification"
    )

    # Time window
    parser.add_argument(
        "--hours", type=int, default=24, help="Lookback window in hours (default: 24, range: 1-168)"
    )
    parser.add_argument(
        "--interval-hours", type=int, default=None, help="Interval hours for periodic runs"
    )

    # Repository limits
    parser.add_argument("--max-repos", type=int, default=5, help="Maximum repositories to scan")
    parser.add_argument(
        "--max-commits-per-repo",
        type=int,
        default=10,
        help="Maximum commits to scan per repository",
    )

    # V5.1 two-pass options
    parser.add_argument(
        "--first-pass-requests",
        type=int,
        default=6,
        help="Request ceiling for first pass per repository (default: 6, range: 1-50)",
    )
    parser.add_argument(
        "--per-repo-requests",
        type=int,
        default=15,
        help="Total request ceiling per repository across both passes (default: 15, range: 1-200)",
    )

    # Request limits
    parser.add_argument("--max-requests", type=int, default=200, help="Maximum API requests budget")
    parser.add_argument(
        "--max-search-requests", type=int, default=12, help="Maximum search requests"
    )
    parser.add_argument(
        "--rate-limit-reserve", type=int, default=0, help="Rate limit reserve to leave unused"
    )
    parser.add_argument("--max-seconds", type=int, default=1800, help="Maximum run time in seconds")

    # Search parameters
    parser.add_argument("--slice-minutes", type=int, default=120, help="Time slice size in minutes")
    parser.add_argument(
        "--sampling", choices=["newest", "spread"], default="newest", help="Sampling strategy"
    )
    parser.add_argument("--language", type=str, default=None, help="Filter by language")
    parser.add_argument(
        "--min-size-kb", type=int, default=None, help="Minimum repository size in KB"
    )
    parser.add_argument(
        "--max-size-kb", type=int, default=None, help="Maximum repository size in KB"
    )

    # Storage and output
    parser.add_argument("--db", type=str, default="data/CodeSentry.db", help="Database path")
    parser.add_argument("--out", type=str, default="data/scan_output", help="Output directory")

    # Modes
    parser.add_argument("--discover-only", action="store_true", help="Discovery only, no scanning")
    parser.add_argument("--probe-only", action="store_true", help="Probe rate limits only")

    # Lock
    parser.add_argument(
        "--lock-stale-hours", type=int, default=6, help="Hours before lock is considered stale"
    )
    parser.add_argument(
        "--allow-escalation", action="store_true", help="Allow breaking stale locks"
    )

    # Legacy flags are retained only to reject old public-scan commands.
    parser.add_argument(
        "--verify", action="store_true", help="Deprecated and refused for public discovery scans"
    )
    parser.add_argument(
        "--verify-high-only",
        action="store_true",
        default=True,
        help="Deprecated and refused for public discovery scans",
    )
    parser.add_argument(
        "--verify-providers",
        type=str,
        default=None,
        help="Deprecated and refused for public discovery scans",
    )
    parser.add_argument(
        "--export-verification-csv",
        type=str,
        default=None,
        help="Deprecated and refused for public discovery scans",
    )
    parser.add_argument(
        "--export-verification-json",
        type=str,
        default=None,
        help="Deprecated and refused for public discovery scans",
    )

    args = parser.parse_args()
    if (
        args.verify
        or args.verify_providers
        or args.export_verification_csv
        or args.export_verification_json
    ):
        parser.error(
            "provider verification is disabled for public discovery scans; "
            "only an owner-authorized workflow may test credentials"
        )
    return args


def main():
    """Main entry point."""
    try:
        import time

        import httpx

        clock = lambda: datetime.now(UTC)
        monotonic = time.monotonic
        sleep = time.sleep
        env = os.environ

        args = parse_args()

        # Get GitHub token from environment
        token = env.get("GITHUB_TOKEN")
        tokens = env.get("GITHUB_TOKENS")
        if not token and not tokens:
            print(
                "ERROR: GITHUB_TOKEN or GITHUB_TOKENS environment variable not set", file=sys.stderr
            )
            sys.exit(6)

        print("Starting CodeSentry public discovery scan")
        print(f"Time: {clock().strftime('%Y-%m-%d %H:%M:%S UTC')}")
        print("Provider verification: disabled for public discovery")
        # Show configured accounts
        usernames = env.get("GITHUB_USERNAMES", env.get("GITHUB_USERNAME", "Unknown"))
        tokens_count = len((tokens or token or "").split(","))
        print(f"Accounts: {usernames} ({tokens_count} token(s))")
        print()

        # Create config
        config = Config(
            hours=args.hours,
            interval_hours=args.interval_hours,
            max_repos=args.max_repos,
            max_commits_per_repo=args.max_commits_per_repo,
            max_requests=args.max_requests,
            max_search_requests=args.max_search_requests,
            rate_limit_reserve=args.rate_limit_reserve,
            max_seconds=args.max_seconds,
            slice_minutes=args.slice_minutes,
            sampling=args.sampling,
            language=args.language,
            min_size_kb=args.min_size_kb,
            max_size_kb=args.max_size_kb,
            db=args.db,
            out=args.out,
            discover_only=args.discover_only,
            probe_only=args.probe_only,
            lock_stale_hours=args.lock_stale_hours,
            allow_escalation=args.allow_escalation,
        )

        # Set up database
        conn = connect(config.db)
        migrate(conn)
        store = Store(conn, clock=clock)
        # Build transport stack
        inner_transport = httpx.HTTPTransport()
        transport_stack = GuardTransport(inner_transport)

        budget = RequestBudget(max_requests=config.max_requests)
        client = MultiAccountClient(transport=transport_stack, budget=budget, sleep=sleep)

        if client.total_accounts() == 0:
            print(
                "ERROR: No GitHub tokens configured. Set GITHUB_TOKENS or GITHUB_TOKEN.",
                file=sys.stderr,
            )
            sys.exit(6)

        # Run the scan
        print("=" * 80)
        print("PHASE 1: SCANNING FOR SECRETS")
        print("=" * 80)

        result = run_scan_recent(
            config=config, client=client, store=store, clock=clock, monotonic=monotonic, sleep=sleep
        )

        # Print scan results
        print(f"\nScan Status: {result['status']}")
        print(f"Repositories scanned: {result.get('repos_scanned', 0)}")
        print(f"Findings: {result.get('findings', 0)}")

        # Close database
        conn.close()

        # Map status to exit code
        status = result["status"]
        if status == "COMPLETED":
            sys.exit(0)
        elif status in ("PARTIAL", "BUDGET_EXHAUSTED"):
            sys.exit(1)
        elif status == "FAILED":
            sys.exit(2)
        elif status == "RATE_LIMIT":
            sys.exit(5)
        else:
            sys.exit(6)

    except KeyboardInterrupt:
        print("\nInterrupted by user", file=sys.stderr)
        sys.exit(6)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(6)


if __name__ == "__main__":
    main()
