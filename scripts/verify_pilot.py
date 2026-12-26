"""End-to-end verification script for pilot system.

This script validates that all pilot components work together correctly.
It performs a mini-pilot run with a small sample and verifies all stages.

Usage:
    python scripts/verify_pilot.py --hour 2026-11-06T07
    python scripts/verify_pilot.py --hour 2026-11-06T07 --archive data/pilot/archive/synthetic.json.gz

Exit codes:
    0 - All checks passed
    1 - One or more checks failed
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

# Add project root to sys.path for direct execution
if __name__ == "__main__":
    project_root = Path(__file__).parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))


def run_command(cmd: list[str]) -> tuple[int, str, str]:
    """Run an argument-vector command and return (exit_code, stdout, stderr)."""
    import subprocess

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=Path(__file__).parent.parent,
        timeout=300,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).parent.parent)},
    )
    return result.returncode, result.stdout, result.stderr


def check(condition: bool, message: str) -> bool:
    """Check a condition and print result."""
    status = "[PASS]" if condition else "[FAIL]"
    print(f"{status} {message}")
    return condition


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify pilot end-to-end")
    parser.add_argument("--hour", required=True, help="Archive hour (YYYY-MM-DDTHH)")
    parser.add_argument(
        "--archive", type=Path, help="Use a local GH Archive fixture instead of downloading it"
    )
    parser.add_argument("--keep-data", action="store_true", help="Keep temp data after test")
    args = parser.parse_args(argv)

    print("=" * 80)
    print("PILOT END-TO-END VERIFICATION")
    print("=" * 80)
    print()

    # Check environment
    print("Step 1: Environment Checks")
    print("-" * 80)

    token = os.getenv("GITHUB_TOKEN")
    checks_passed = []

    checks_passed.append(check(token is not None, "GITHUB_TOKEN environment variable set"))
    checks_passed.append(check(len(token) > 20 if token else False, "GITHUB_TOKEN appears valid"))

    # Check imports
    try:
        from app.pilot.archive import ingest_archive  # noqa: F401
        from app.pilot.inspector import run_inspection  # noqa: F401
        from app.pilot.sampler import select_pushes  # noqa: F401
        from app.pilot.store import PilotStore  # noqa: F401

        checks_passed.append(check(True, "All pilot modules importable"))
    except ImportError as e:
        checks_passed.append(check(False, f"Import failed: {e}"))
        print("\nCannot proceed without imports.")
        return 1

    print()

    # Create temp directory for test data
    if args.keep_data:
        temp_dir = Path("data/verify_pilot_test")
        temp_dir.mkdir(parents=True, exist_ok=True)
    else:
        temp_dir = Path(tempfile.mkdtemp(prefix="pilot_verify_"))

    archive_dir = temp_dir / "archive"
    archive_dir.mkdir(exist_ok=True)
    db_path = temp_dir / "test.db"

    print(f"Test data directory: {temp_dir}")
    print()

    # Step 2: Use a supplied local fixture or fetch the requested archive.
    print("Step 2: Load Archive")
    print("-" * 80)

    if args.archive:
        archive_file = args.archive.resolve()
        archive_ok = archive_file.is_file()
        checks_passed.append(check(archive_ok, f"Local archive exists: {archive_file.name}"))
        if not archive_ok:
            print("\nCannot proceed without the supplied local archive.")
            return 1
    else:
        fetch_cmd = [
            sys.executable,
            str(Path(__file__).parent / "pilot.py"),
            "fetch",
            "--hour",
            args.hour,
            "--out-dir",
            str(archive_dir),
        ]
        code, stdout, stderr = run_command(fetch_cmd)
        checks_passed.append(check(code == 0, "fetch command succeeded"))
        archive_files = list(archive_dir.glob("*.json.gz"))
        checks_passed.append(
            check(
                len(archive_files) == 1,
                f"Archive file created: {archive_files[0].name if archive_files else 'NONE'}",
            )
        )
        if not archive_files:
            print("\nCannot proceed without an archive file.")
            return 1
        archive_file = archive_files[0]
    print()

    # Step 3: Ingest
    print("Step 3: Ingest Archive")
    print("-" * 80)

    ingest_cmd = [
        sys.executable,
        str(Path(__file__).parent / "pilot.py"),
        "ingest",
        "--file",
        str(archive_file),
        "--db",
        str(db_path),
        "--max-events",
        "1000",
    ]
    code, stdout, stderr = run_command(ingest_cmd)

    checks_passed.append(check(code == 0, "ingest command succeeded"))
    checks_passed.append(check(db_path.exists(), f"Database created at {db_path}"))

    # Verify database content
    if db_path.exists():
        conn = sqlite3.connect(db_path)
        candidate_count = conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE state='candidate'"
        ).fetchone()[0]
        checks_passed.append(check(candidate_count > 0, f"Candidates stored: {candidate_count}"))

        # Check ingestion stats
        ingest_stats = conn.execute(
            "SELECT push, eligible FROM pilot_ingest_stats ORDER BY ingested_at DESC LIMIT 1"
        ).fetchone()
        if ingest_stats:
            push_count, eligible = ingest_stats
            checks_passed.append(check(push_count > 0, f"Push events found: {push_count}"))
            checks_passed.append(check(eligible > 0, f"Eligible pushes: {eligible}"))

        conn.close()
    else:
        print("\nCannot proceed without database.")
        return 1

    print()

    # Step 4: Select
    print("Step 4: Select Pushes")
    print("-" * 80)

    # Use smaller sample for verification
    push_budget = min(20, candidate_count)
    select_cmd = [
        sys.executable,
        str(Path(__file__).parent / "pilot.py"),
        "select",
        "--db",
        str(db_path),
        "--push-budget",
        str(push_budget),
        "--control-fraction",
        "0.5",
        "--seed",
        "42",
    ]
    code, stdout, stderr = run_command(select_cmd)

    checks_passed.append(check(code == 0, "select command succeeded"))

    # Verify selection
    conn = sqlite3.connect(db_path)
    selected_count = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE state='selected'"
    ).fetchone()[0]
    control_count = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='control'"
    ).fetchone()[0]
    scored_count = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE stratum='scored'"
    ).fetchone()[0]

    checks_passed.append(
        check(selected_count == push_budget, f"Selected {selected_count}/{push_budget} pushes")
    )
    checks_passed.append(check(control_count > 0, f"Control stratum: {control_count}"))
    checks_passed.append(check(scored_count > 0, f"Scored stratum: {scored_count}"))
    checks_passed.append(
        check(control_count + scored_count == selected_count, "Stratum sizes sum correctly")
    )

    conn.close()
    print()

    # Step 5: Run Inspection
    print("Step 5: Run Inspection")
    print("-" * 80)

    # Use small request budget for verification
    max_requests = min(50, push_budget * 3)
    run_cmd = [
        sys.executable,
        str(Path(__file__).parent / "pilot.py"),
        "run",
        "--db",
        str(db_path),
        "--max-requests",
        str(max_requests),
        "--per-push-requests",
        "3",
        "--limit-pushes",
        str(push_budget),
    ]

    # Set GITHUB_TOKEN in command environment
    code, stdout, stderr = run_command(run_cmd)

    checks_passed.append(check(code == 0, "run command succeeded"))

    # Verify inspection results
    conn = sqlite3.connect(db_path)
    inspected_count = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status IS NOT NULL"
    ).fetchone()[0]
    complete_count = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE result_status='COMPLETE'"
    ).fetchone()[0]
    requests_used = (
        conn.execute(
            "SELECT SUM(requests_used) FROM pilot_pushes WHERE requests_used IS NOT NULL"
        ).fetchone()[0]
        or 0
    )

    checks_passed.append(check(inspected_count > 0, f"Pushes inspected: {inspected_count}"))
    checks_passed.append(check(complete_count > 0, f"Complete inspections: {complete_count}"))
    checks_passed.append(check(requests_used > 0, f"API requests used: {requests_used}"))
    checks_passed.append(
        check(
            requests_used <= max_requests, f"Within request budget: {requests_used}/{max_requests}"
        )
    )

    # Check if any findings were detected
    findings_count = conn.execute("SELECT COUNT(*) FROM pilot_findings").fetchone()[0]
    print(f"[INFO] Findings detected: {findings_count}")

    conn.close()
    print()

    # Step 6: Report
    print("Step 6: Generate Report")
    print("-" * 80)

    report_cmd = [
        sys.executable,
        str(Path(__file__).parent / "pilot.py"),
        "report",
        "--db",
        str(db_path),
        "--format",
        "json",
    ]
    code, stdout, stderr = run_command(report_cmd)

    checks_passed.append(check(code == 0, "report command succeeded"))

    try:
        report = json.loads(stdout)
        checks_passed.append(check("ingestion" in report, "Report contains ingestion stats"))
        checks_passed.append(check("selection" in report, "Report contains selection stats"))
        checks_passed.append(check("inspection" in report, "Report contains inspection stats"))
        checks_passed.append(
            check("scoring_performance" in report, "Report contains scoring performance")
        )
        checks_passed.append(check("decision" in report, "Report contains decision"))

        # Verify key metrics
        if "scoring_performance" in report:
            lift = report["scoring_performance"].get("lift_factor", 0)
            print(f"[INFO] Scoring lift: {lift}x")

        if "inspection" in report:
            success_rate = report["inspection"].get("success_rate", 0)
            print(f"[INFO] Inspection success rate: {success_rate}%")

    except json.JSONDecodeError:
        checks_passed.append(check(False, "Report output is valid JSON"))

    print()

    # Step 7: Database Integrity
    print("Step 7: Database Integrity Checks")
    print("-" * 80)

    conn = sqlite3.connect(db_path)

    # Check referential integrity
    orphan_findings = conn.execute("""
        SELECT COUNT(*) FROM pilot_findings f
        WHERE NOT EXISTS (SELECT 1 FROM pilot_pushes p WHERE p.event_id = f.event_id)
    """).fetchone()[0]
    checks_passed.append(check(orphan_findings == 0, f"No orphan findings: {orphan_findings}"))

    # Check data consistency (scores can be negative by design, range is -15 to 30)
    out_of_range_scores = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE score < -15 OR score > 30"
    ).fetchone()[0]
    checks_passed.append(
        check(
            out_of_range_scores == 0,
            f"All scores in valid range [-15, 30]: {out_of_range_scores} out of range",
        )
    )

    invalid_commits = conn.execute(
        "SELECT COUNT(*) FROM pilot_pushes WHERE length(head) != 40 OR length(before) != 40"
    ).fetchone()[0]
    checks_passed.append(
        check(invalid_commits == 0, f"All commit SHAs valid: {invalid_commits} invalid")
    )

    # Check state transitions
    invalid_states = conn.execute("""
        SELECT COUNT(*) FROM pilot_pushes
        WHERE state='selected' AND stratum IS NULL
    """).fetchone()[0]
    checks_passed.append(
        check(invalid_states == 0, f"All selected pushes have stratum: {invalid_states} missing")
    )

    conn.close()
    print()

    # Cleanup
    if not args.keep_data:
        print("Cleaning up test data...")
        import shutil

        shutil.rmtree(temp_dir)
        print(f"Removed {temp_dir}")
    else:
        print(f"Test data kept at: {temp_dir}")

    print()
    print("=" * 80)
    print("VERIFICATION SUMMARY")
    print("=" * 80)

    passed = sum(checks_passed)
    total = len(checks_passed)

    print(f"Checks passed: {passed}/{total}")

    if passed == total:
        print("\nPILOT VERDICT: PASS")
        print("[SUCCESS] All verification checks passed!")
        print("The pilot system is working correctly end-to-end.")
        return 0
    else:
        failed = total - passed
        print(f"\nPILOT VERDICT: FAIL ({failed}/{total} checks failed)")
        print(f"[FAILURE] {failed} checks failed.")
        print("Review the output above for details.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
