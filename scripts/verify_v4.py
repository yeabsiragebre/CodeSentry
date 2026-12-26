"""V4 verification script - fast, honest, background-safe.

Checks V4 implementation status by reading previously produced artifacts.
Use --run-all to regenerate artifacts (takes ~10 minutes).
"""

import argparse
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

# Insert project root at the top
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_junit(xml_path, min_tests=0, project_root=None):
    """Parse JUnit XML and check results."""
    # Check if file exists
    if not xml_path.exists():
        return "ERROR", f"{xml_path.name} not found"

    # Check staleness if project_root provided
    if project_root:
        # Get newest commit that touched app/ or tests/
        result = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "--", "app", "tests"],
            capture_output=True,
            text=True,
            cwd=project_root,
        )
        if result.returncode == 0 and result.stdout.strip():
            newest_commit_time = int(result.stdout.strip())
            xml_mtime = int(xml_path.stat().st_mtime)
            if xml_mtime < newest_commit_time:
                return "ERROR", f"{xml_path.name} is stale (older than newest app/tests commit)"

    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()

        # Sum over all testsuite elements (handles both <testsuites> and <testsuite> roots)
        tests = 0
        failures = 0
        errors = 0
        skipped = 0

        for suite in root.iter("testsuite"):
            tests += int(suite.get("tests", 0))
            failures += int(suite.get("failures", 0))
            errors += int(suite.get("errors", 0))
            skipped += int(suite.get("skipped", 0))

        # Zero tests is never a pass
        if tests == 0:
            return "ERROR", "0 tests found"
        if failures > 0 or errors > 0:
            return "FAIL", f"{tests} tests, {failures} failures, {errors} errors"
        if tests < min_tests:
            return "FAIL", f"only {tests} tests collected, expected >= {min_tests}"
        return "PASS", f"{tests} tests, {skipped} skipped"
    except Exception as e:
        return "ERROR", str(e)


def run_check(num, name, evidence_fn):
    """Run a check and return result."""
    print(f"CHECK {num}: {name}")
    status, evidence = evidence_fn()
    print(f"  -> {status}: {evidence}")
    return (name, status, evidence)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-all", action="store_true", help="Run all background checks")
    args = parser.parse_args()

    project_root = Path(__file__).parent.parent
    results = []

    if args.run_all:
        print("Running all checks in background...")
        print()

        # Start mandatory tests
        print("Starting mandatory tests...")
        p1 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pytest",
                "-m",
                "v4_mandatory",
                "-q",
                "-rs",
                "-p",
                "no:cacheprovider",
                "--junitxml=data/mandatory.xml",
            ],
            stdout=open(project_root / "data" / "mandatory_bg.txt", "w"),
            stderr=subprocess.STDOUT,
            cwd=project_root,
        )

        # Start full suite
        print("Starting full suite...")
        p2 = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--junitxml=data/pytest_full.xml",
            ],
            stdout=open(project_root / "data" / "full_bg.txt", "w"),
            stderr=subprocess.STDOUT,
            cwd=project_root,
        )

        # Wait with progress
        start = time.time()
        while p1.poll() is None or p2.poll() is None:
            elapsed = int(time.time() - start)
            print(f"\rRunning... {elapsed}s elapsed", end="", flush=True)
            time.sleep(30)

        print(f"\nAll checks completed in {int(time.time() - start)}s")
        print()

    # Check 1: Working tree clean
    result = subprocess.run(
        ["git", "status", "--short"], capture_output=True, text=True, cwd=project_root
    )
    status = "PASS" if not result.stdout.strip() else "FAIL"
    evidence = "clean" if status == "PASS" else "dirty"
    results.append(run_check(1, "Working tree clean", lambda: (status, evidence)))

    # Check 2: Detection frozen
    result = subprocess.run(
        ["git", "diff", "--quiet", "e864d0d", "--", "app/detection"], cwd=project_root
    )
    status = "PASS" if result.returncode == 0 else "FAIL"
    evidence = "frozen" if status == "PASS" else "modified"
    results.append(run_check(2, "Detection frozen", lambda: (status, evidence)))

    # Check 3: Import rules
    result = subprocess.run(
        [sys.executable, "scripts/check_imports.py"], capture_output=True, cwd=project_root
    )
    status = "PASS" if result.returncode == 0 else "FAIL"
    evidence = "hold" if status == "PASS" else "violations"
    results.append(run_check(3, "Import rules", lambda: (status, evidence)))

    # Check 4: Lint
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "."], capture_output=True, cwd=project_root
    )
    status = "PASS" if result.returncode == 0 else "FAIL"
    evidence = f"exit {result.returncode}"
    results.append(run_check(4, "Lint", lambda: (status, evidence)))

    # Check 5: Schema contract
    def check_schema():
        db_path = project_root / "data" / "verify_temp.db"
        if db_path.exists():
            db_path.unlink()

        try:
            from app.storage.db import connect, migrate

            conn = connect(str(db_path))
            migrate(conn)

            cursor = conn.execute("PRAGMA user_version")
            version = cursor.fetchone()[0]

            if version != 2:
                return "FAIL", f"user_version={version}"

            required_cols = {
                "investigations": [
                    "investigation_id",
                    "run_id",
                    "repo_id",
                    "ref",
                    "head_sha",
                    "status",
                    "reached_root",
                    "is_shallow",
                    "limit_hit",
                    "detector_hash",
                ],
                "exposures": ["exposure_id", "investigation_id", "state", "head_sha", "max_level"],
                "findings": ["finding_id", "exposure_id", "origin"],
            }

            for table, cols in required_cols.items():
                cursor = conn.execute(f"PRAGMA table_info({table})")
                table_cols = [row[1] for row in cursor.fetchall()]
                missing = [c for c in cols if c not in table_cols]
                if missing:
                    return "FAIL", f"{table} missing {missing}"

            conn.close()
            return "PASS", "user_version=2, all columns present"
        except Exception as e:
            return "ERROR", str(e)

    results.append(run_check(5, "Schema contract", check_schema))

    # Check 6: Mandatory tests
    def check_mandatory():
        return check_junit(
            project_root / "data" / "mandatory.xml", min_tests=20, project_root=project_root
        )

    results.append(run_check(6, "Mandatory tests", check_mandatory))

    # Check 7: Full suite
    def check_full():
        return check_junit(
            project_root / "data" / "pytest_full.xml", min_tests=500, project_root=project_root
        )

    results.append(run_check(7, "Full suite", check_full))

    # Check 8: Seeded end to end
    def check_seeded():
        db_path = project_root / "data" / "verify_v4.db"
        if not db_path.exists():
            return "ERROR", "verify_v4.db not found"

        try:
            conn = sqlite3.connect(str(db_path))

            # Get investigation details
            cursor = conn.execute(
                "SELECT investigation_id, status, reached_root, is_shallow, commits_failed, limit_hit "
                "FROM investigations ORDER BY investigation_id"
            )
            investigations = cursor.fetchall()

            print("  Investigation details:")
            for (
                inv_id,
                status,
                reached_root,
                is_shallow,
                commits_failed,
                limit_hit,
            ) in investigations:
                print(
                    f"    Investigation {inv_id}: status={status}, reached_root={reached_root}, "
                    f"is_shallow={is_shallow}, commits_failed={commits_failed}, limit_hit={limit_hit}"
                )

            # Count exposures by state for each investigation
            for inv_id, _, _, _, _, _ in investigations:
                cursor = conn.execute(
                    "SELECT state, superseded, COUNT(*) FROM exposures WHERE investigation_id = ? "
                    "GROUP BY state, superseded",
                    (inv_id,),
                )
                exp_counts = cursor.fetchall()
                print(f"    Investigation {inv_id} exposures:")
                for state, superseded, count in exp_counts:
                    sup_str = "superseded" if superseded else "current"
                    print(f"      {state} ({sup_str}): {count}")

            # Verify requirements
            inv_count = sum(
                1
                for _, status, reached_root, is_shallow, commits_failed, _ in investigations
                if status in ("COMPLETED", "PARTIAL")
                and reached_root == 1
                and is_shallow == 0
                and commits_failed == 0
            )

            cursor = conn.execute(
                "SELECT COUNT(*) FROM exposures WHERE investigation_id = 1 AND superseded = 1"
            )
            superseded_count = cursor.fetchone()[0]

            cursor = conn.execute(
                "SELECT state, COUNT(*) FROM exposures WHERE superseded = 0 GROUP BY state"
            )
            states = dict(cursor.fetchall())

            conn.close()

            if inv_count < 2:
                return "FAIL", f"only {inv_count} valid investigations"
            if superseded_count == 0:
                return "FAIL", "no superseded exposures from first run"
            if "historically_exposed" not in states or states["historically_exposed"] < 1:
                return "FAIL", "no non-superseded historical exposures"

            return (
                "PASS",
                f"{inv_count} investigations, {superseded_count} superseded, states={states}",
            )
        except Exception as e:
            return "ERROR", str(e)

    results.append(run_check(8, "Seeded end to end", check_seeded))

    # Check 9: Leaks
    def check_leaks():
        db_path = project_root / "data" / "verify_v4.db"
        if not db_path.exists():
            return "ERROR", "verify_v4.db not found"

        # Check all relevant files
        files_to_check = [
            db_path,
            project_root / "data" / "verify_v4.db-wal",
            project_root / "data" / "verify_v4.html",
        ]

        print("  Files checked:")
        for fpath in files_to_check:
            if fpath.exists():
                size = fpath.stat().st_size
                print(f"    {fpath.name}: {size} bytes")

        # Run leak check on database
        result = subprocess.run(
            [sys.executable, "scripts/seeded_repo/leak_check.py", str(db_path)],
            capture_output=True,
            text=True,
            cwd=project_root,
        )

        if result.returncode != 0:
            return "FAIL", f"db check failed: {result.stdout[:50]}"

        # Check HTML file
        html_path = project_root / "data" / "verify_v4.html"
        if html_path.exists():
            result = subprocess.run(
                [sys.executable, "scripts/seeded_repo/leak_check.py", str(html_path)],
                capture_output=True,
                text=True,
                cwd=project_root,
            )
            if result.returncode != 0:
                return "FAIL", "html check failed"

        # Check --tracked-files
        result = subprocess.run(
            [sys.executable, "scripts/seeded_repo/leak_check.py", str(db_path), "--tracked-files"],
            capture_output=True,
            text=True,
            cwd=project_root,
        )

        if result.returncode != 0:
            return "FAIL", "tracked-files check failed"

        # Count hits
        hit_count = result.stdout.count("HIT:")
        print(f"  Hit count: {hit_count}")

        return (
            "PASS",
            f"no leaks in {len([f for f in files_to_check if f.exists()])} files, {hit_count} hits",
        )

    results.append(run_check(9, "Leaks", check_leaks))

    # Check 10: CLI smoke
    def check_cli():
        db_path = project_root / "data" / "verify_v4.db"
        if not db_path.exists():
            return "ERROR", "verify_v4.db not found"

        for cmd in ["investigations", "exposures", "coverage"]:
            result = subprocess.run(
                [sys.executable, "scripts/CodeSentry.py", "--db", str(db_path), cmd],
                capture_output=True,
                text=True,
                cwd=project_root,
            )
            if result.returncode != 0:
                return "FAIL", f"{cmd} failed"

        # Check caveat text
        result = subprocess.run(
            [sys.executable, "scripts/CodeSentry.py", "--db", str(db_path), "exposures"],
            capture_output=True,
            text=True,
            cwd=project_root,
        )
        if "does NOT mean it was rotated" not in result.stdout:
            return "FAIL", "missing caveat text"

        return "PASS", "all commands work"

    results.append(run_check(10, "CLI smoke", check_cli))

    # Check 11: Stale documents
    def check_stale():
        stale = [
            "docs/V4_VERDICT.md",
            "docs/V4_FINAL_REPORT.md",
            "docs/V4_COMPLETION_REPORT.md",
            "docs/v4-gate-ledger.md",
        ]
        existing = [d for d in stale if (project_root / d).exists()]

        if existing:
            return "FAIL", f"found: {existing}"

        # Check v4-report.md is recent
        report_path = project_root / "docs" / "v4-report.md"
        if not report_path.exists():
            return "FAIL", "v4-report.md missing"

        # Get last commit time of app/history
        result = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "app/history"],
            capture_output=True,
            text=True,
            cwd=project_root,
        )
        if result.returncode == 0:
            last_commit = int(result.stdout.strip())
            report_time = report_path.stat().st_mtime
            if report_time < last_commit:
                return "FAIL", "v4-report.md outdated"

        return "PASS", "no stale documents"

    results.append(run_check(11, "Stale documents", check_stale))

    # Print summary table
    print()
    print("=" * 80)
    print(f"{'CHECK':<30} {'RESULT':<10} {'EVIDENCE':<40}")
    print("=" * 80)
    for check, status, evidence in results:
        print(f"{check:<30} {status:<10} {evidence:<40}")
    print("=" * 80)
    print()

    # Write to file (gitignored)
    output_path = project_root / "data" / "v4-verify-output.txt"
    with open(output_path, "w") as f:
        f.write(f"{'CHECK':<30} {'RESULT':<10} {'EVIDENCE':<40}\n")
        f.write("=" * 80 + "\n")
        for check, status, evidence in results:
            f.write(f"{check:<30} {status:<10} {evidence:<40}\n")
        f.write("=" * 80 + "\n")

    # Determine verdict
    failing = [i + 1 for i, (_, status, _) in enumerate(results) if status != "PASS"]

    if not failing:
        verdict = "V4 VERDICT: COMPLETE"
    else:
        verdict = f"V4 VERDICT: INCOMPLETE (checks: {', '.join(map(str, failing))})"

    print(verdict)

    with open(output_path, "a") as f:
        f.write(f"\n{verdict}\n")

    sys.exit(0 if not failing else 1)


if __name__ == "__main__":
    main()
