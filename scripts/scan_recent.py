#!/usr/bin/env python3
"""Scan recently-pushed GitHub repositories for exposed secrets.

Usage:
    python scripts/scan_recent.py --hours 24 --max-repos 5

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
from app.storage import db as storage_db
from app.storage.store import Store


def parse_args():
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Scan recently-pushed GitHub repositories for exposed secrets"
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
        help="Total request ceiling per repository across both passes (default: 15, range: 1-200, must be >= first-pass-requests)",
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

    # Deprecated V5.3 flag retained only to give existing commands a clear refusal.
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Deprecated; provider verification is prohibited in public discovery scans",
    )
    parser.add_argument(
        "--verify-all-levels",
        action="store_true",
        help="Deprecated with --verify; public discovery cannot verify credentials",
    )

    args = parser.parse_args()
    if args.verify or args.verify_all_levels:
        parser.error(
            "provider verification is disabled for public discovery scans; "
            "use only an owner-authorized verification workflow"
        )
    return args


def resolve_runtime(
    injected_clock=None, injected_monotonic=None, injected_sleep=None, injected_env=None
):
    """Resolve runtime dependencies - ONE function for all entry points."""
    import time

    clock = injected_clock or (lambda: datetime.now(UTC))
    monotonic = injected_monotonic or time.monotonic
    sleep = injected_sleep or time.sleep
    env = injected_env or os.environ

    return clock, monotonic, sleep, env


def main():
    """Main entry point."""
    try:
        # Resolve runtime dependencies FIRST
        clock, monotonic, sleep, env = resolve_runtime()

        args = parse_args()

        # Get GitHub token from environment
        token = env.get("GITHUB_TOKEN")
        tokens = env.get("GITHUB_TOKENS")
        if not token and not tokens:
            print(
                "ERROR: GITHUB_TOKEN or GITHUB_TOKENS environment variable not set", file=sys.stderr
            )
            sys.exit(6)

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
        conn = storage_db.connect(config.db)
        storage_db.migrate(conn)
        store = Store(conn, clock=clock)

        # Build transport stack BEFORE creating client
        import httpx

        inner_transport = httpx.HTTPTransport()
        transport_stack = GuardTransport(inner_transport)

        budget = RequestBudget(max_requests=config.max_requests)
        # Pass tokens resolved from the injectable runtime environment. Letting
        # MultiAccountClient reread os.environ can diverge from this command's
        # env abstraction and makes probe-only behavior order dependent in tests.
        client = MultiAccountClient(
            tokens=tokens or token,
            transport=transport_stack,
            budget=budget,
            sleep=sleep,
        )

        if client.total_accounts() == 0:
            print(
                "ERROR: No GitHub tokens configured. Set GITHUB_TOKENS or GITHUB_TOKEN.",
                file=sys.stderr,
            )
            sys.exit(6)

        # Probe rate limits if requested
        if args.probe_only:
            try:
                # Print token status per D6/D9
                if tokens:
                    tokens_count = len([value for value in tokens.split(",") if value.strip()])
                    print(f"GITHUB_TOKENS set: yes ({tokens_count} token(s))")
                else:
                    print("GITHUB_TOKEN set: yes (1 token)")

                # Fetch rate limit from API
                client._request("GET", "/rate_limit")
                rate_limit = client.rate_limit
                if rate_limit:
                    print(f"Core: {rate_limit.remaining}/{rate_limit.limit}")
                    # Search limit would require separate endpoint
                    print("Search: unknown/unknown")

                # Effective budget
                effective_budget = config.max_requests - config.rate_limit_reserve
                print(f"Effective budget: {effective_budget}")

                conn.close()
                sys.exit(0)
            except Exception as e:
                print(f"ERROR: {type(e).__name__}", file=sys.stderr)
                conn.close()
                sys.exit(6)

        # Run public discovery scan (provider verification is not permitted here).
        try:
            # Print scan start info
            print(f"Starting scan at {clock().strftime('%Y-%m-%d %H:%M:%S UTC')}")
            usernames = env.get("GITHUB_USERNAMES", env.get("GITHUB_USERNAME", "Unknown"))
            tokens_count = len((tokens or token or "").split(","))
            print(f"Accounts: {usernames} ({tokens_count} token(s))")
            print("Provider verification: disabled for public discovery")
            print()

            result = run_scan_recent(
                config=config,
                client=client,
                store=store,
                clock=clock,
                monotonic=monotonic,
                sleep=sleep,
                out_dir=config.out,
            )

            # Print summary
            print(f"\n{'=' * 80}")
            print("SCAN COMPLETE")
            print(f"{'=' * 80}")
            print(f"Run {result.run_id}: {result.status}")
            print(f"Discovered: {result.discovered}, Selected: {result.selected}")
            print(f"Repos scanned: {len(result.repos)}")
            total_findings = sum(r.findings for r in result.repos)
            print(f"Total findings: {total_findings}")
            print(f"{'=' * 80}\n")

            # Exit code per D9
            if result.status == "COMPLETED":
                sys.exit(0)
            elif result.status == "PARTIAL":
                sys.exit(1)
            else:  # FAILED
                # Check for auth error
                if any(r.reason == "AUTH_ERROR" for r in result.repos):
                    sys.exit(4)
                sys.exit(2)

        except KeyboardInterrupt:
            print("\nInterrupted by user", file=sys.stderr)
            sys.exit(6)
        except Exception as e:
            print(f"ERROR: {type(e).__name__}", file=sys.stderr)
            sys.exit(6)
        finally:
            conn.close()

    except KeyboardInterrupt:
        print("\nInterrupted by user", file=sys.stderr)
        sys.exit(6)
    except Exception as e:
        print(f"ERROR: {type(e).__name__}", file=sys.stderr)
        sys.exit(6)


if __name__ == "__main__":
    main()
