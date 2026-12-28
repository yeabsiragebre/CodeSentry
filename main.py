"""CodeSentry scan worker, completion-driven scheduler, and V8 entry point."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

PROJECT_ROOT = Path(__file__).resolve().parent
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_RUN_ID = re.compile(r"(?i)\bRun\s+ID\s*:\s*(\d+)\b")
_CONTACT_EMAIL = re.compile(r"^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$")


class _RunIdTee:
    """Forward scanner output while noting any persisted run ID it announces."""

    def __init__(self, target: TextIO) -> None:
        self.target = target
        self.run_id: int | None = None
        self._tail = ""

    def write(self, value: str) -> int:
        written = self.target.write(value)
        self._tail = (self._tail + value)[-1024:]
        match = _RUN_ID.search(self._tail)
        if match:
            self.run_id = int(match.group(1))
        return written

    def flush(self) -> None:
        self.target.flush()

    def isatty(self) -> bool:
        return self.target.isatty()

    @property
    def encoding(self) -> str | None:
        return self.target.encoding


def _enabled(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


def _run_cli(*arguments: str) -> int:
    """Run an existing CLI stage without putting secrets in process arguments."""
    from app.storage.db import is_postgres_configured

    command = [sys.executable, str(PROJECT_ROOT / "scripts" / "CodeSentry.py")]
    if not is_postgres_configured():
        command.extend(("--db", os.getenv("CODESENTRY_DB_PATH", "data/CodeSentry.db")))
    command.extend(arguments)
    try:
        return subprocess.run(command, cwd=PROJECT_ROOT, check=False).returncode
    except OSError as exc:
        print(f"Post-scan command could not start ({type(exc).__name__}).", file=sys.stderr)
        return 1


def _post_scan(run_id: int) -> bool:
    """Run optional exports and disclosure jobs for the persisted scan run."""
    failed = False
    print(f"\nPost-scan stages for run {run_id}:")

    if _enabled("CODESENTRY_SCAN_PRINT_FINDINGS", default=False):
        status = _run_cli("findings", "--run", str(run_id), "--commit-report", "--limit", "15")
        if status:
            print(f"Masked findings report failed (exit {status}).", file=sys.stderr)
            failed = True
    else:
        print("Masked finding details: omitted from worker logs.")

    export_dir = os.getenv("CODESENTRY_SCAN_EXPORT_DIR", "").strip()
    if export_dir:
        destination = Path(export_dir)
        if not destination.is_absolute():
            destination = PROJECT_ROOT / destination
        try:
            destination.mkdir(parents=True, exist_ok=True)
            export_path = destination / f"findings-run-{run_id}-commit-search.csv"
        except OSError as exc:
            print(f"Masked CSV export path is unavailable ({type(exc).__name__}).", file=sys.stderr)
            failed = True
        else:
            status = _run_cli(
                "findings",
                "--run",
                str(run_id),
                "--commit-report",
                "--csv",
                str(export_path),
            )
            if status:
                print(f"Masked CSV export failed (exit {status}).", file=sys.stderr)
                failed = True
            else:
                print(f"Masked CSV export: {export_path}")
    else:
        print("Masked CSV export: disabled (CODESENTRY_SCAN_EXPORT_DIR is unset).")

    mail_enabled = _enabled("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", default=True)
    auto_enabled = _enabled("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", default=True)
    if mail_enabled and auto_enabled:
        print("Disclosure worker: enabled; processing findings for this run.")
        status = _run_cli(
            "disclosure",
            "auto-worker",
            "--limit",
            "0",
            "--run-id",
            str(run_id),
        )
        if status:
            print(
                f"Disclosure worker failed (exit {status}); scan data is retained.", file=sys.stderr
            )
            failed = True
    elif not mail_enabled:
        print("Disclosure worker: disabled by CODESENTRY_DISCLOSURE_EMAIL_ENABLED.")
    else:
        print("Disclosure worker: not run (automatic delivery is disabled).")

    if _enabled("CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED"):
        status = _run_cli("disclosure", "report-email")
        if status:
            print(f"Operator report failed (exit {status}).", file=sys.stderr)
            failed = True
    else:
        print("Operator report email: disabled.")

    return failed


def _invoke_scanner(arguments: list[str]) -> int:
    """Invoke the scanner entry point behind a testable, side-effect boundary."""
    from scripts.scan_commits_v6 import main as scan_main

    return scan_main(arguments)


def _run_scan(arguments: list[str]) -> tuple[int, int | None]:
    """Run one scanner invocation, then its configured post-scan stages."""
    if (
        _enabled("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", default=True)
        and _enabled("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", default=True)
    ):
        contact_email = os.getenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "").strip()
        if not _CONTACT_EMAIL.fullmatch(contact_email):
            print(
                "Scan not started: CODESENTRY_DISCLOSURE_CONTACT_EMAIL must be set to a "
                "valid monitored reply address while automatic disclosure delivery is enabled.",
                file=sys.stderr,
                flush=True,
            )
            return 2, None
    scanner_output = _RunIdTee(sys.stdout)
    with contextlib.redirect_stdout(scanner_output):
        scan_status = _invoke_scanner(arguments)
    if scanner_output.run_id is None:
        print("No persisted scan run ID was reported; post-scan stages were skipped.")
        return (scan_status or 1), None
    post_scan_failed = _post_scan(scanner_output.run_id)
    if post_scan_failed and scan_status in {0, 2}:
        return 3, scanner_output.run_id
    return scan_status, scanner_output.run_id


def _schedule_settings() -> dict[str, int | float]:
    """Read and validate the completion-driven schedule settings."""
    try:
        delay_seconds = int(os.getenv("CODESENTRY_SCHEDULE_DELAY_SECONDS", "1800"))
        max_scan_seconds = int(os.getenv("CODESENTRY_SCHEDULE_MAX_SCAN_SECONDS", "10800"))
        overlap_minutes = int(os.getenv("CODESENTRY_SCHEDULE_OVERLAP_MINUTES", "15"))
        lookback_cap_hours = float(os.getenv("CODESENTRY_SCHEDULE_LOOKBACK_CAP_HOURS", "4"))
    except ValueError as exc:
        raise ValueError("schedule settings must be numeric") from exc

    if delay_seconds < 60:
        raise ValueError("CODESENTRY_SCHEDULE_DELAY_SECONDS must be at least 60")
    if not 30 <= max_scan_seconds <= 86_400:
        raise ValueError("CODESENTRY_SCHEDULE_MAX_SCAN_SECONDS must be 30..86400")
    if not 0 <= overlap_minutes <= 180:
        raise ValueError("CODESENTRY_SCHEDULE_OVERLAP_MINUTES must be 0..180")
    minimum_lookback_hours = max_scan_seconds / 3600 + delay_seconds / 3600 + overlap_minutes / 60
    if not minimum_lookback_hours <= lookback_cap_hours <= 168:
        raise ValueError(
            "CODESENTRY_SCHEDULE_LOOKBACK_CAP_HOURS must cover the scan timeout, "
            "post-scan delay, and overlap; and must be at most 168"
        )
    return {
        "delay_seconds": delay_seconds,
        "max_scan_seconds": max_scan_seconds,
        "overlap_minutes": overlap_minutes,
        "lookback_cap_hours": lookback_cap_hours,
    }


def _schedule(max_cycles: int = 0) -> int:
    """Run a single-instance scan loop, waiting after each finished cycle."""
    try:
        settings = _schedule_settings()
    except ValueError as exc:
        print(f"Invalid schedule configuration: {exc}", file=sys.stderr)
        return 2

    delay_seconds = int(settings["delay_seconds"])
    max_scan_seconds = int(settings["max_scan_seconds"])
    overlap_minutes = int(settings["overlap_minutes"])
    lookback_cap_hours = float(settings["lookback_cap_hours"])
    from app.monitor.commit_search_lock import CommitSearchLock, CommitSearchLockError
    from app.storage.db import database_lock_target

    database_path = Path(os.getenv("CODESENTRY_DB_PATH", "data/CodeSentry.db"))
    try:
        lock_target = database_lock_target(database_path)
    except ValueError as exc:
        print(
            f"Scheduler not started: invalid PostgreSQL connection setting ({exc}).",
            file=sys.stderr,
        )
        return 2
    if isinstance(lock_target, Path):
        lock_target = lock_target.with_name(f"{lock_target.name}.scheduler")
    scheduler_lock = CommitSearchLock(lock_target, lock_key=0x434F444553434844)
    try:
        scheduler_lock.acquire()
    except CommitSearchLockError as exc:
        print(f"Scheduler not started: {exc}.", file=sys.stderr)
        return 2

    stop_event = threading.Event()
    previous_handlers: dict[signal.Signals, signal.Handlers] = {}

    def handle_shutdown(signum: int, _frame: object) -> None:
        stop_event.set()
        print(f"Scheduler received {signal.Signals(signum).name}; stopping after this cycle.")

    watched_signals = (signal.SIGINT, signal.SIGTERM)
    previous_handlers = {sig: signal.getsignal(sig) for sig in watched_signals}
    for watched_signal in watched_signals:
        signal.signal(watched_signal, handle_shutdown)

    print(
        "CodeSentry completion-driven scheduler started: "
        f"workers={os.getenv('CODESENTRY_SCAN_WORKERS', '16')}, "
        f"scan timeout={max_scan_seconds}s, wait-after-cycle={delay_seconds}s, "
        f"lookback cap={lookback_cap_hours:g}h, overlap={overlap_minutes}m."
    )
    print("Each scan and its post-scan stages finish before the 30-minute wait begins.")

    cycles = 0
    try:
        while not stop_event.is_set():
            print(f"\nSchedule cycle {cycles + 1}: starting one bounded scan.", flush=True)
            scan_status, run_id = _run_scan(
                [
                    "--scheduled-once",
                    "--hours",
                    str(lookback_cap_hours),
                    "--overlap-minutes",
                    str(overlap_minutes),
                    "--max-seconds",
                    str(max_scan_seconds),
                ]
            )
            cycles += 1
            if run_id is None and scan_status == 1:
                print("Scheduler stopped because the scan could not start.", file=sys.stderr)
                return 1
            print(
                f"Schedule cycle {cycles} ended: run_id={run_id or 'none'}, exit={scan_status}.",
                flush=True,
            )
            if max_cycles and cycles >= max_cycles:
                print("Configured schedule cycle count reached.")
                return 0
            if not stop_event.is_set():
                print(f"Next scan starts in {delay_seconds} seconds after this cycle.", flush=True)
                if stop_event.wait(delay_seconds):
                    break
    except KeyboardInterrupt:
        stop_event.set()
        print("Stopping completion-driven scheduler.", flush=True)
    finally:
        for watched_signal, previous_handler in previous_handlers.items():
            signal.signal(watched_signal, previous_handler)
        scheduler_lock.release()
    return 0


def load_local_environment(path: Path | None = None) -> None:
    """Load simple KEY=value entries without overriding platform environment.

    Cloud platforms should inject secrets and settings directly. This reader
    exists for local Python commands and intentionally does not expand shell
    expressions or print loaded values.
    """
    env_path = path or PROJECT_ROOT / ".env"
    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[7:].strip()
        if not _ENV_NAME.fullmatch(name):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ.setdefault(name, value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codesentry",
        description="Run CodeSentry's commit scanner or V8 web application.",
        epilog=(
            "Use 'python main.py scan' for one scan or 'python main.py schedule' "
            "for a single-instance loop. Set CODESENTRY_SCAN_* and "
            "CODESENTRY_SCHEDULE_* values in the worker environment."
        ),
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("scan", "schedule", "serve", "health", "config"),
        help=(
            "scan once, run the completion-driven scan loop, serve the V8 API, "
            "inspect safe health, or print safe configuration"
        ),
    )
    return parser


def _safe_configuration() -> dict[str, object]:
    """Return operational settings without returning credentials or secrets."""
    from app.storage.db import is_postgres_configured

    return {
        "scan": {
            "hours": os.getenv("CODESENTRY_SCAN_HOURS", "3.25"),
            "start_page": os.getenv("CODESENTRY_SCAN_START_PAGE", "1"),
            "end_page": os.getenv("CODESENTRY_SCAN_END_PAGE", "10"),
            "per_page": os.getenv("CODESENTRY_SCAN_PER_PAGE", "100"),
            "max_commits": os.getenv("CODESENTRY_SCAN_MAX_COMMITS", "0"),
            "max_seconds": os.getenv("CODESENTRY_SCAN_MAX_SECONDS", "7200"),
            "workers": os.getenv("CODESENTRY_SCAN_WORKERS", "16"),
        },
        "database_backend": "postgresql" if is_postgres_configured() else "sqlite",
        "database_path": os.getenv("CODESENTRY_DB_PATH", "data/CodeSentry.db"),
        "post_scan": {
            "print_masked_findings": _enabled("CODESENTRY_SCAN_PRINT_FINDINGS"),
            "masked_csv_export": bool(os.getenv("CODESENTRY_SCAN_EXPORT_DIR", "").strip()),
            "disclosure_email_enabled": _enabled(
                "CODESENTRY_DISCLOSURE_EMAIL_ENABLED", default=True
            ),
            "automatic_disclosure_enabled": _enabled(
                "CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", default=True
            ),
            "human_approval_required": _enabled(
                "CODESENTRY_DISCLOSURE_HUMAN_APPROVAL_REQUIRED", default=False
            ),
            "operator_report_enabled": _enabled("CODESENTRY_OPERATOR_REPORT_EMAIL_ENABLED"),
        },
        "schedule": {
            "mode": "completion-driven single-instance loop",
            "delay_seconds": os.getenv("CODESENTRY_SCHEDULE_DELAY_SECONDS", "1800"),
            "scan_timeout_seconds": os.getenv("CODESENTRY_SCHEDULE_MAX_SCAN_SECONDS", "10800"),
            "overlap_minutes": os.getenv("CODESENTRY_SCHEDULE_OVERLAP_MINUTES", "15"),
            "lookback_cap_hours": os.getenv("CODESENTRY_SCHEDULE_LOOKBACK_CAP_HOURS", "4"),
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        load_local_environment()
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    if not arguments or arguments[0] in {"-h", "--help"}:
        parser.print_help()
        return 0 if arguments else 2

    command = arguments.pop(0)
    if command not in {"scan", "schedule", "serve", "health", "config"}:
        parser.error(f"unknown command: {command}")

    if command == "schedule":
        schedule_parser = argparse.ArgumentParser(
            prog="codesentry schedule",
            description=(
                "Scan immediately, then wait the configured delay after each scan "
                "and post-scan stage before starting the next dynamic window."
            ),
        )
        schedule_parser.add_argument(
            "--max-cycles",
            type=int,
            default=0,
            help="stop after this many cycles (0 runs until SIGINT/SIGTERM)",
        )
        schedule_args = schedule_parser.parse_args(arguments)
        if schedule_args.max_cycles < 0:
            schedule_parser.error("--max-cycles cannot be negative")
        return _schedule(schedule_args.max_cycles)

    if command in {"scan", "health"}:
        from scripts.scan_commits_v6 import main as scan_main

        scanner_arguments = arguments
        if command == "health":
            scanner_arguments = ["--health", *arguments]
        if command == "health":
            return scan_main(scanner_arguments)
        return _run_scan(scanner_arguments)[0]

    if command == "serve":
        if arguments:
            parser.error("serve does not take scanner arguments")
        from app.v8.server import main as serve_main

        serve_main()
        return 0

    if arguments:
        parser.error("config does not take arguments")
    print(json.dumps(_safe_configuration(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
