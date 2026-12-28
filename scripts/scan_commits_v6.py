#!/usr/bin/env python3
"""Run a bounded, persistent GitHub commit-message scan (V6)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.config.settings import setting
from app.github.budget import RequestBudget
from app.github.multi_account import MultiAccountClient
from app.github.rate_controller import RateLimitController, RateLimitedTransport
from app.github.transport import GuardTransport
from app.monitor.commit_search_lock import CommitSearchLock, CommitSearchLockError
from app.monitor.commit_search_runner import CommitSearchConfig, run_commit_search
from app.monitor.local_review import review_scan_candidates
from app.monitor.scheduler import plan_hourly_window, run_hourly
from app.storage.db import connect, database_lock_target, is_postgres_configured, migrate
from app.storage.store import Store


def _environment_number(
    parser: argparse.ArgumentParser,
    name: str,
    default: int | float,
    cast: type[int] | type[float],
) -> int | float:
    raw_value = os.environ.get(name)
    if raw_value is None or not raw_value.strip():
        return default
    try:
        return cast(raw_value.strip())
    except ValueError:
        parser.error(f"{name} must be a valid {cast.__name__}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search public GitHub commit messages and inspect matching patches."
    )
    parser.add_argument(
        "--hours",
        type=float,
        default=_environment_number(parser, "CODESENTRY_SCAN_HOURS", 3.25, float),
    )
    parser.add_argument("--slice-minutes", type=int, default=60)
    parser.add_argument("--min-slice-minutes", type=int, default=15)
    parser.add_argument(
        "--start-page",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_START_PAGE", 1, int),
    )
    parser.add_argument(
        "--per-page",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_PER_PAGE", 100, int),
    )
    parser.add_argument(
        "--max-pages-per-query",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_END_PAGE", 10, int),
    )
    parser.add_argument(
        "--max-commits",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_MAX_COMMITS", 0, int),
        help="Maximum unique commits to inspect; 0 disables this cap (the time limit still applies).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_WORKERS", 16, int),
        help="Worker count for concurrent search pages and commit details (1-128). Default 16.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help="Optional per-run request cap; omitted by default (GitHub rate limits still apply)",
    )
    parser.add_argument(
        "--max-seconds",
        type=int,
        default=_environment_number(parser, "CODESENTRY_SCAN_MAX_SECONDS", 7200, int),
    )
    parser.add_argument(
        "--resume-run", type=int, help="Resume an interrupted/partial run by its run ID"
    )
    parser.add_argument(
        "--hourly",
        action="store_true",
        help="Run immediately, then align recurring runs to UTC hours",
    )
    parser.add_argument(
        "--scheduled-once",
        action="store_true",
        help="Run one dynamically windowed scheduled scan, then exit",
    )
    parser.add_argument(
        "--overlap-minutes",
        type=int,
        default=15,
        help="Repeat this much of the previous hourly window to tolerate late indexing",
    )
    parser.add_argument("--db", help="Use a specific local SQLite database file")
    parser.add_argument(
        "--health", action="store_true", help="Print safe latest-run health and exit"
    )
    parser.add_argument(
        "--stop-file", help="Stop after the current request/detail batch when this file exists"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    default_db_path = os.getenv("CODESENTRY_DB_PATH", "data/CodeSentry.db")
    try:
        use_postgres = is_postgres_configured() and args.db is None
    except ValueError as exc:
        print(f"Scan not started: invalid PostgreSQL connection setting ({exc}).", file=sys.stderr)
        return 2
    db_path = args.db or default_db_path
    if args.health:
        if not use_postgres and not Path(db_path).exists():
            print(
                json.dumps(
                    {"state": "NO_DATABASE", "latest_run": None, "task_counts": {}}, indent=2
                )
            )
            return 0
        conn = connect() if use_postgres else connect(db_path)
        try:
            print(
                json.dumps(
                    Store(conn, clock=lambda: datetime.now(UTC)).get_commit_search_health(),
                    indent=2,
                )
            )
            return 0
        finally:
            conn.close()

    token = os.environ.get("CODESENTRY_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    tokens = os.environ.get("CODESENTRY_GITHUB_TOKENS") or os.environ.get("GITHUB_TOKENS")
    if not token and not tokens:
        print("CODESENTRY_GITHUB_TOKEN or CODESENTRY_GITHUB_TOKENS is required.", file=sys.stderr)
        return 1

    try:
        config = CommitSearchConfig(
            hours=args.hours,
            slice_minutes=args.slice_minutes,
            min_slice_minutes=args.min_slice_minutes,
            start_page=args.start_page,
            max_pages_per_query=args.max_pages_per_query,
            max_commits=args.max_commits,
            workers=args.workers,
            max_requests=args.max_requests,
            max_seconds=args.max_seconds,
            per_page=args.per_page,
        )
    except ValueError as exc:
        print(f"Invalid scan limits: {exc}", file=sys.stderr)
        return 1

    if not use_postgres:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_target = database_lock_target(db_path) if use_postgres else Path(db_path)
    except ValueError as exc:
        print(f"Scan not started: invalid PostgreSQL connection setting ({exc}).", file=sys.stderr)
        return 2
    scan_lock = CommitSearchLock(lock_target)
    try:
        scan_lock.acquire()
    except CommitSearchLockError as exc:
        print(f"Scan not started: {exc}.", file=sys.stderr)
        return 2
    try:
        conn = connect() if use_postgres else connect(db_path)
    except Exception:
        scan_lock.release()
        raise
    previous_handlers: dict[signal.Signals, signal.Handlers] = {}
    try:
        migrate(conn)
        store = Store(conn, clock=lambda: datetime.now(UTC))
        recovered_runs = store.interrupt_unowned_commit_search_runs()
        if recovered_runs:
            print(
                "Recovered interrupted commit-search run(s): "
                + ", ".join(str(run_id) for run_id in recovered_runs)
                + ". Their saved progress is preserved.",
                flush=True,
            )
        stop_event = Event()
        watched_signals = (signal.SIGINT, signal.SIGTERM)
        previous_handlers = {sig: signal.getsignal(sig) for sig in watched_signals}

        def handle_shutdown(signum: int, _frame: object) -> None:
            stop_event.set()
            print(
                f"Received {signal.Signals(signum).name}; stopping after the active request.",
                flush=True,
            )
            previous_handler = previous_handlers.get(signum)
            if callable(previous_handler):
                previous_handler(signum, _frame)

        for watched_signal in watched_signals:
            signal.signal(watched_signal, handle_shutdown)

        def stop_requested() -> bool:
            return stop_event.is_set() or bool(args.stop_file and Path(args.stop_file).exists())

        def run_scheduled_once() -> int:
            """Run one bounded window after the most recently planned window."""
            if stop_requested():
                stop_event.set()
                return 0
            now = datetime.now(UTC)
            previous_text = store.get_latest_commit_search_window_end()
            previous_end = (
                datetime.fromisoformat(previous_text.replace("Z", "+00:00"))
                if previous_text
                else None
            )
            try:
                window_start, window_end, coverage_gap = plan_hourly_window(
                    now,
                    previous_window_end=previous_end,
                    lookback=timedelta(hours=config.hours),
                    overlap=timedelta(minutes=args.overlap_minutes),
                )
            except ValueError as exc:
                print(f"Invalid scheduled window: {exc}", file=sys.stderr, flush=True)
                stop_event.set()
                return 1
            metadata = {
                "schedule_trigger": "completion_driven",
                "planned_at": now.isoformat().replace("+00:00", "Z"),
                "previous_window_end": previous_text,
                "overlap_minutes": args.overlap_minutes,
                "max_lookback_hours": config.hours,
                "coverage_gap": (
                    {
                        "start": coverage_gap[0].isoformat().replace("+00:00", "Z"),
                        "end": coverage_gap[1].isoformat().replace("+00:00", "Z"),
                    }
                    if coverage_gap
                    else None
                ),
            }
            if coverage_gap:
                print(
                    "WARNING: scheduled lookback cap leaves a coverage gap: "
                    f"{coverage_gap[0].isoformat()}..{coverage_gap[1].isoformat()} UTC",
                    file=sys.stderr,
                    flush=True,
                )
            return run_once(
                scan_window=(window_start, window_end),
                run_metadata=metadata,
            )

        def run_once(
            resume_run_id: int | None = None,
            *,
            scan_window: tuple[datetime, datetime] | None = None,
            run_metadata: dict | None = None,
        ) -> int:
            if stop_requested():
                stop_event.set()
                return 0
            started_at = datetime.now(UTC)
            started_clock = time.monotonic()
            run_label = f"resume {resume_run_id}" if resume_run_id else "new run"
            print("\n" + "=" * 72, flush=True)
            print(f"CODESENTRY COMMIT-SEARCH RUN ({run_label})", flush=True)
            print(f"Started: {started_at.isoformat(timespec='seconds')}", flush=True)
            if scan_window is None:
                scope = f"last {config.hours:g}h"
            else:
                scope = (
                    f"{scan_window[0].astimezone(UTC).isoformat(timespec='seconds')}.."
                    f"{scan_window[1].astimezone(UTC).isoformat(timespec='seconds')} UTC"
                )
            print(
                f"Scope: {scope} | pages {config.start_page}-"
                f"{config.max_pages_per_query} | {config.per_page} results/page | "
                f"{len(config.keywords)} keyword phrases",
                flush=True,
            )
            print(
                f"Limits: {config.max_commits if config.max_commits else 'no unique-commit cap'} | "
                f"{config.max_seconds}s | "
                f"{config.max_requests if config.max_requests is not None else 'no per-run request cap'} | "
                f"workers={config.workers}",
                flush=True,
            )
            print("=" * 72, flush=True)
            try:
                review_elapsed_seconds = 0.0
                review_summary = None
                rate_controller = RateLimitController(
                    max_concurrent=config.workers,
                    search_interval_seconds=config.search_interval_seconds,
                )
                with MultiAccountClient(
                    budget=RequestBudget(max_requests=config.max_requests),
                    rate_controller=rate_controller,
                    transport=RateLimitedTransport(
                        GuardTransport(httpx.HTTPTransport()),
                        rate_controller,
                    ),
                ) as client:
                    if client.total_accounts() == 0:
                        print("No GitHub tokens configured.", file=sys.stderr)
                        return 1
                    result = run_commit_search(
                        config,
                        client=client,
                        store=store,
                        resume_run_id=resume_run_id,
                        should_stop=stop_requested,
                        scan_window=scan_window,
                        run_metadata=run_metadata,
                        on_run_started=lambda run_id: print(f"Run ID: {run_id}", flush=True),
                    )
                try:
                    if (
                        setting("CODESENTRY_LOCAL_REVIEW_ENABLED", "true") or "true"
                    ).lower() == "true":
                        review_started = time.perf_counter()
                        review_summary = review_scan_candidates(
                            conn, result.run_id, result.local_review_candidates
                        )
                        review_elapsed_seconds = time.perf_counter() - review_started
                        print(
                            "Local candidate review (offline deterministic rules): "
                            f"pass={review_summary['pass']}, fail={review_summary['fail']}, "
                            f"unsure={review_summary['unsure']}, "
                            f"error={review_summary['error']}, "
                            f"skipped={review_summary['skipped']}, "
                            f"persisted={review_summary.get('reviews_persisted', 0)}, "
                            f"unmatched={review_summary.get('reviews_unmatched', 0)}, "
                            f"elapsed={review_elapsed_seconds:.2f}s, "
                            f"reasons={review_summary.get('reason_counts', {})}",
                            flush=True,
                        )
                except Exception as exc:
                    # The scan is already durable. A missing review must never
                    # be treated as PASS by the disclosure eligibility query.
                    print(
                        f"Local review failed ({type(exc).__name__}); automatic notices remain blocked.",
                        file=sys.stderr,
                        flush=True,
                    )
                finally:
                    # Candidate values are transient and must not remain alive
                    # through summary generation or any later scan work.
                    result.local_review_candidates.clear()
                if stop_requested():
                    stop_event.set()
                configured_scope_finished = result.stop_reason == "PAGE_LIMIT"
                display_status = (
                    "FINISHED_WITHIN_CONFIGURED_BOUNDS"
                    if configured_scope_finished
                    else result.status
                )
                performance = rate_controller.performance_snapshot()
                request_latency = performance.get("request_latency", {})
                search_latency = request_latency.get("search", {})
                core_latency = request_latency.get("core", {})
                print(
                    "\n" + "=" * 72 + "\n"
                    "SCAN SUMMARY\n"
                    f"Run ID: {result.run_id}\n"
                    f"Outcome: {display_status} (database status: {result.status})\n"
                    f"Started: {started_at.isoformat(timespec='seconds')}\n"
                    f"Finished: {datetime.now(UTC).isoformat(timespec='seconds')}\n"
                    f"Elapsed: {time.monotonic() - started_clock:.1f} seconds\n"
                    f"Scan stage: {result.elapsed_seconds:.1f} seconds; "
                    f"local review stage: {review_elapsed_seconds:.1f} seconds\n"
                    f"Pages: {result.pages_completed} complete, {result.pages_incomplete} incomplete, "
                    f"{result.pages_deferred} deferred, {result.pages_failed} failed\n"
                    f"Commits: {result.commits_inspected} inspected, "
                    f"{result.commits_skipped_known} already known, "
                    f"{result.commits_failed} detail failures "
                    f"({result.commits_not_found} unavailable/404)\n"
                    f"Findings: {result.findings} instances; "
                    f"{result.unique_credential_values} unique values seen this run\n"
                    f"Finding types: {json.dumps(result.findings_by_type or {}, sort_keys=True)}\n"
                    f"Coverage: {(result.coverage or {}).get('coverage_state', 'UNKNOWN')}\n"
                    f"Workers: {rate_controller.peak_in_flight} peak in flight / {config.workers} configured\n"
                    f"Requests: {result.requests_sent}; retries: {client.retry_count}; "
                    f"rate-limit responses: {rate_controller.rate_limit_events}\n"
                    "Request timing (mean/p95): "
                    f"search={search_latency.get('mean_seconds', 0.0):.3f}/"
                    f"{search_latency.get('p95_seconds', 0.0):.3f}s, "
                    f"detail={core_latency.get('mean_seconds', 0.0):.3f}/"
                    f"{core_latency.get('p95_seconds', 0.0):.3f}s; "
                    f"pacing wait={performance.get('pacing_wait_seconds', 0.0):.1f}s, "
                    f"slot wait={performance.get('slot_wait_seconds', 0.0):.1f}s\n"
                    f"Stop reason: {result.stop_reason or 'none'}\n"
                    "=" * 72,
                    flush=True,
                )
                # PAGE_LIMIT is the configured search boundary, not an operational
                # failure. Keep the database record and coverage partial/resumable,
                # while allowing callers to run post-scan steps for this bounded run.
                # Also allow COMPLETED scan with findings to proceed to delivery.
                return 0 if result.status == "COMPLETED" or configured_scope_finished else 2
            except Exception as exc:
                print(
                    f"Scan failed after {time.monotonic() - started_clock:.1f} seconds: "
                    f"{type(exc).__name__}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
                return 1

        if args.hourly and args.scheduled_once:
            print("--hourly cannot be combined with --scheduled-once", file=sys.stderr)
            return 1
        if args.scheduled_once:
            if args.resume_run is not None:
                print("--resume-run cannot be combined with --scheduled-once", file=sys.stderr)
                return 1
            return run_scheduled_once()

        if args.hourly:
            if args.resume_run is not None:
                print("--resume-run cannot be combined with --hourly", file=sys.stderr)
                return 1
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

            def run_hourly_tick() -> int:
                if stop_requested():
                    stop_event.set()
                    return 0
                stale_before = (
                    (datetime.now(UTC) - timedelta(seconds=config.max_seconds + 300))
                    .isoformat()
                    .replace("+00:00", "Z")
                )
                resumable_id = store.find_resumable_commit_search_run(stale_before=stale_before)
                if resumable_id is not None:
                    print(f"Resuming unfinished commit-search run {resumable_id}.", flush=True)
                    try:
                        return run_once(resumable_id)
                    except ValueError as exc:
                        print(
                            f"Run {resumable_id} cannot be resumed with this configuration: {exc}. "
                            "Starting a new scheduled scan.",
                            file=sys.stderr,
                            flush=True,
                        )
                now = datetime.now(UTC)
                previous_text = store.get_latest_commit_search_window_end()
                previous_end = (
                    datetime.fromisoformat(previous_text.replace("Z", "+00:00"))
                    if previous_text
                    else None
                )
                try:
                    window_start, window_end, coverage_gap = plan_hourly_window(
                        now,
                        previous_window_end=previous_end,
                        lookback=timedelta(hours=config.hours),
                        overlap=timedelta(minutes=args.overlap_minutes),
                    )
                except ValueError as exc:
                    print(f"Invalid hourly overlap: {exc}", file=sys.stderr, flush=True)
                    stop_event.set()
                    return 1
                metadata = {
                    "schedule_trigger": "hourly",
                    "planned_at": now.isoformat().replace("+00:00", "Z"),
                    "previous_window_end": previous_text,
                    "overlap_minutes": args.overlap_minutes,
                    "coverage_gap": (
                        {
                            "start": coverage_gap[0].isoformat().replace("+00:00", "Z"),
                            "end": coverage_gap[1].isoformat().replace("+00:00", "Z"),
                        }
                        if coverage_gap
                        else None
                    ),
                }
                return run_once(scan_window=(window_start, window_end), run_metadata=metadata)

            try:
                run_hourly(run_hourly_tick, stop_event=stop_event)
            except KeyboardInterrupt:
                stop_event.set()
                print("Stopping hourly scheduler after the active scan exits.", flush=True)
            return 0
        return run_once(args.resume_run)
    finally:
        conn.close()
        scan_lock.release()
        for watched_signal, previous_handler in previous_handlers.items():
            signal.signal(watched_signal, previous_handler)


if __name__ == "__main__":
    # Keep direct CLI execution aligned with `python main.py scan` while tests
    # that call main() retain an isolated, explicitly configured environment.
    from main import load_local_environment

    load_local_environment()
    raise SystemExit(main())
