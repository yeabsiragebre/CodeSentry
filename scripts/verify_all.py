"""Verification script for V3 storage implementation."""

import sqlite3
import subprocess
import sys
from pathlib import Path

project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


def run_check(name, func):
    """Run a check and return result."""
    print(f"\nCHECK {name}")
    try:
        result, evidence, output = func()
        # Print last 8 lines of output
        lines = output.strip().split("\n")
        for line in lines[-8:]:
            print(line)
        return name, result, evidence
    except Exception as e:
        print(f"ERROR: {e}")
        return name, "ERROR", str(e)


def check_working_tree():
    """Check 1: Working tree clean."""
    result = subprocess.run(
        ["git", "status", "--short"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    status_output = result.stdout.strip()

    branch_result = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    branch = branch_result.stdout.strip()

    sha_result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    sha = sha_result.stdout.strip()

    output = f"Branch: {branch}\nHEAD: {sha}\nStatus:\n{status_output}"

    if status_output == "":
        return "PASS", "working tree clean", output
    else:
        return "FAIL", f"{len(status_output.split(chr(10)))} dirty files", output


def check_tests():
    """Check 2: Tests pass."""
    result = subprocess.run(
        ["python", "-m", "pytest", "-q"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    # Parse results
    passed = failed = errors = 0
    for line in output.split("\n"):
        if " passed" in line:
            parts = line.split()
            for i, part in enumerate(parts):
                if part == "passed":
                    try:
                        passed = int(parts[i - 1])
                    except (ValueError, IndexError):
                        pass
                elif part == "failed" and i > 0:
                    try:
                        failed = int(parts[i - 1].rstrip(","))
                    except (ValueError, IndexError):
                        pass
                elif "error" in part.lower() and i > 0:
                    try:
                        errors = int(parts[i - 1].rstrip(","))
                    except (ValueError, IndexError):
                        pass

    # Get collection counts
    collect_result = subprocess.run(
        ["python", "-m", "pytest", "--collect-only", "-q"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    # Count by directory
    dir_counts = {}
    for line in collect_result.stdout.split("\n"):
        if "::" in line:
            parts = line.split("::")
            if len(parts) >= 2:
                path_parts = parts[0].split("/")
                if len(path_parts) >= 2:
                    dir_key = f"{path_parts[0]}/{path_parts[1]}"
                    dir_counts[dir_key] = dir_counts.get(dir_key, 0) + 1

    collection_output = "\nTest counts by directory:\n"
    for dir_path, count in sorted(dir_counts.items()):
        collection_output += f"  {dir_path}: {count}\n"

    full_output = output + collection_output

    if failed == 0 and errors == 0 and passed > 0:
        return "PASS", f"{passed} passed", full_output
    else:
        return "FAIL", f"{passed}p {failed}f {errors}e", full_output


def check_lint():
    """Check 3: Ruff passes."""
    result = subprocess.run(
        ["python", "-m", "ruff", "check", "."],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    if result.returncode == 0:
        return "PASS", "no lint errors", output
    else:
        return "FAIL", f"exit {result.returncode}", output


def check_detector_frozen():
    """Check 4: Detector unchanged since e864d0d."""
    result = subprocess.run(
        ["git", "diff", "--quiet", "e864d0d", "--", "app/detection"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    if result.returncode == 0:
        return "PASS", "no changes", output if output else "no changes to app/detection"
    else:
        return "FAIL", "detector modified", output


def check_import_rules():
    """Check 5: Import isolation."""
    import_check_path = project_root / "scripts" / "check_imports.py"

    if not import_check_path.exists():
        # Create the script
        script_content = '''"""Check import isolation rules."""
import ast
import sys
from pathlib import Path

def get_imports(file_path):
    """Extract imports from a Python file."""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            tree = ast.parse(f.read())
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module.split('.')[0])
        return imports
    except Exception:
        return set()

def check_rules():
    """Check import rules."""
    root = Path(__file__).parent.parent
    violations = []

    # Rule 1: app/detection must not import app.storage or app.github
    for py_file in (root / "app" / "detection").rglob("*.py"):
        imports = get_imports(py_file)
        if "app" in imports:
            # Check for full imports
            with open(py_file, 'r') as f:
                content = f.read()
                if "from app.storage" in content or "import app.storage" in content:
                    violations.append(f"{py_file.relative_to(root)}: imports app.storage")
                if "from app.github" in content or "import app.github" in content:
                    violations.append(f"{py_file.relative_to(root)}: imports app.github")

    # Rule 2: app/storage must not import app.github
    for py_file in (root / "app" / "storage").rglob("*.py"):
        imports = get_imports(py_file)
        if "app" in imports:
            with open(py_file, 'r') as f:
                content = f.read()
                if "from app.github" in content or "import app.github" in content:
                    violations.append(f"{py_file.relative_to(root)}: imports app.github")

    if violations:
        for v in violations:
            print(f"VIOLATION: {v}")
        return 1
    else:
        print("import rules hold")
        return 0

if __name__ == "__main__":
    sys.exit(check_rules())
'''
        import_check_path.write_text(script_content, encoding="utf-8")

    result = subprocess.run(
        ["python", str(import_check_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    if result.returncode == 0:
        return "PASS", "isolation verified", output
    else:
        return "FAIL", "violations found", output


def check_leak():
    """Check 6: No secret leakage."""
    results = []

    # Check tracked files
    result = subprocess.run(
        ["python", "scripts/seeded_repo/leak_check.py", "--tracked-files"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    if result.returncode == 0:
        results.append("tracked files: clean")
    else:
        return "FAIL", "tracked files leaked", output

    # Check database files
    db_files = ["data/v3_check.db", "data/v3_check.db-wal", "data/v3_check.html"]

    for db_file in db_files:
        db_path = project_root / db_file
        if db_path.exists():
            result = subprocess.run(
                ["python", "scripts/seeded_repo/leak_check.py", str(db_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode == 0:
                results.append(f"{db_file}: clean")
            else:
                return "FAIL", f"{db_file} leaked", result.stdout + result.stderr
        else:
            results.append(f"{db_file}: file absent")

    return "PASS", "; ".join(results), output


def check_database_facts():
    """Check 7: Database integrity."""
    db_path = project_root / "data" / "v3_check.db"

    if not db_path.exists():
        return "ERROR", "database not found", "data/v3_check.db does not exist"

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    output_lines = []

    # Schema version
    cursor = conn.execute("PRAGMA user_version")
    version = cursor.fetchone()[0]
    output_lines.append(f"Schema version: {version}")

    # Foreign key check
    cursor = conn.execute("PRAGMA foreign_key_check")
    fk_violations = cursor.fetchall()
    output_lines.append(f"Foreign key violations: {len(fk_violations)}")

    # Runs
    cursor = conn.execute("SELECT run_id, status FROM scan_runs ORDER BY run_id")
    runs = cursor.fetchall()
    output_lines.append(f"Total runs: {len(runs)}")
    for run_id, status in runs:
        cursor_commits = conn.execute(
            "SELECT COUNT(*) FROM commits_processed WHERE run_id = ?", (run_id,)
        )
        commit_count = cursor_commits.fetchone()[0]
        output_lines.append(f"  Run {run_id}: {status}, {commit_count} commits")

    # Findings
    cursor = conn.execute("SELECT COUNT(*) FROM findings")
    total_findings = cursor.fetchone()[0]
    output_lines.append(f"Total findings: {total_findings}")

    cursor = conn.execute("SELECT level, COUNT(*) FROM findings GROUP BY level ORDER BY level DESC")
    for level, count in cursor.fetchall():
        output_lines.append(f"  {level}: {count}")

    cursor = conn.execute("SELECT status, COUNT(*) FROM findings GROUP BY status ORDER BY status")
    output_lines.append("By status:")
    for status, count in cursor.fetchall():
        output_lines.append(f"  {status}: {count}")

    # Max evidence length
    cursor = conn.execute("SELECT MAX(LENGTH(evidence_json)) FROM findings")
    max_evidence = cursor.fetchone()[0]
    output_lines.append(f"Max evidence_json length: {max_evidence}")

    # Control characters and < check
    cursor = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE path LIKE '%<%' OR variable_name LIKE '%<%'"
    )
    angle_count = cursor.fetchone()[0]
    output_lines.append(f"Fields containing '<': {angle_count}")

    cursor = conn.execute("SELECT COUNT(*) FROM repositories WHERE full_name LIKE '%<%'")
    repo_angle = cursor.fetchone()[0]
    output_lines.append(f"Repositories with '<': {repo_angle}")

    conn.close()

    output = "\n".join(output_lines)

    if len(fk_violations) == 0 and total_findings > 0:
        return "PASS", f"{total_findings} findings, schema v{version}", output
    else:
        return "FAIL", "integrity issues", output


def check_findings_parity():
    """Check 8: Findings match between database and scan."""
    import json
    from collections import defaultdict

    # Run local scan into verify_local directory
    verify_dir = project_root / "data" / "verify_local"
    verify_dir.mkdir(exist_ok=True)

    seeded_repo = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")
    if not seeded_repo.exists():
        return "ERROR", "seeded repo not found", str(seeded_repo)

    subprocess.run(
        [
            "python",
            "scripts/seeded_repo/run_local_scan.py",
            "--repo-dir",
            str(seeded_repo),
            "--out",
            str(verify_dir),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=project_root,
    )

    # Load scan findings from verify_local/findings.json
    scan_findings = set()
    findings_file = verify_dir / "findings.json"
    if findings_file.exists():
        with open(findings_file, encoding="utf-8") as f:
            findings_data = json.load(f)
            for finding in findings_data:
                scan_findings.add(
                    (
                        finding["commit_sha"],
                        finding["path"],
                        finding["line_start"],
                        finding["line_end"],
                    )
                )

    # Get findings from database
    db_path = project_root / "data" / "v3_check.db"
    if not db_path.exists():
        return "ERROR", "database not found", str(db_path)

    conn = sqlite3.connect(str(db_path))
    cursor = conn.execute(
        "SELECT commit_sha, path, line_start, line_end, level FROM findings ORDER BY commit_sha, path, line_start"
    )
    db_findings_raw = cursor.fetchall()
    db_findings = set((sha, path, start, end) for sha, path, start, end, level in db_findings_raw)
    conn.close()

    # Compare sets
    only_scan = scan_findings - db_findings
    only_db = db_findings - scan_findings

    # Build output
    output_lines = [
        f"Scan findings: {len(scan_findings)}",
        f"Database findings: {len(db_findings)}",
        f"Only in scan: {len(only_scan)}",
        f"Only in database: {len(only_db)}",
    ]

    # Classify differences
    if only_scan or only_db:
        # Check for overlaps (collapsed findings)
        by_commit_path = defaultdict(list)
        for sha, path, start, end, level in db_findings_raw:
            by_commit_path[(sha, path)].append((start, end, level))

        collapsed = []
        missing = []

        for key in only_scan:
            sha, path, start, end = key
            # Check if another DB finding in same commit+path overlaps
            overlapping = False
            for db_start, db_end, db_level in by_commit_path.get((sha, path), []):
                if not (end < db_start or start > db_end):  # ranges overlap
                    overlapping = True
                    break

            if overlapping:
                collapsed.append((sha[:8], path, f"{start}-{end}", "COLLAPSED"))
            else:
                missing.append((sha[:8], path, f"{start}-{end}", "MISSING"))

        output_lines.append("")
        output_lines.append("Differences (up to 10):")
        for item in (collapsed + missing)[:10]:
            output_lines.append(f"  {item[0]} {item[1]} lines {item[2]} {item[3]}")

    output = "\n".join(output_lines)

    if scan_findings == db_findings:
        return "PASS", f"sets match: {len(db_findings)} findings", output
    else:
        return "FAIL", f"{len(scan_findings)} scan vs {len(db_findings)} db", output


def check_idempotence():
    """Check 9: Re-scan is idempotent."""
    import shutil

    original_db = project_root / "data" / "v3_check.db"
    copy_db = project_root / "data" / "verify_copy.db"

    if not original_db.exists():
        return "ERROR", "original db not found", str(original_db)

    # Get original findings count
    conn = sqlite3.connect(str(original_db))
    cursor = conn.execute("SELECT COUNT(*) FROM findings")
    original_count = cursor.fetchone()[0]

    # Get latest run status
    cursor = conn.execute("SELECT status FROM run_repositories ORDER BY run_id DESC LIMIT 1")
    row = cursor.fetchone()
    _ = row[0] if row else None  # original status (unused but checked)

    conn.close()

    # Copy database
    shutil.copy(str(original_db), str(copy_db))

    # Run scan with same arguments
    seeded_repo = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")
    result = subprocess.run(
        [
            "python",
            "scripts/scan_local_to_db.py",
            "--repo-dir",
            str(seeded_repo),
            "--db",
            str(copy_db),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = result.stdout + result.stderr

    # Check the copy
    conn = sqlite3.connect(str(copy_db))

    # Get newest run
    cursor = conn.execute(
        "SELECT run_id, commits_inspected, status FROM run_repositories ORDER BY run_id DESC LIMIT 1"
    )
    row = cursor.fetchone()
    if row:
        newest_run_id, commits_inspected, newest_status = row
    else:
        commits_inspected = -1
        newest_status = None

    # Get findings count
    cursor = conn.execute("SELECT COUNT(*) FROM findings")
    copy_count = cursor.fetchone()[0]

    conn.close()

    output_msg = f"{commits_inspected} commits, {copy_count} findings, status {newest_status}"

    if commits_inspected == 0 and copy_count == original_count and newest_status == "COMPLETED":
        return "PASS", output_msg, output
    else:
        return "FAIL", output_msg, output


def main():
    """Run all checks."""
    print("=" * 80)
    print("V3 VERIFICATION")
    print("=" * 80)

    checks = [
        ("1: working tree", check_working_tree),
        ("2: tests", check_tests),
        ("3: lint", check_lint),
        ("4: detector frozen", check_detector_frozen),
        ("5: import rules", check_import_rules),
        ("6: leak check", check_leak),
        ("7: database facts", check_database_facts),
        ("8: findings parity", check_findings_parity),
        ("9: idempotence", check_idempotence),
    ]

    results = []
    for name, func in checks:
        result = run_check(name, func)
        results.append(result)

    # Print table
    print("\n" + "=" * 80)
    print("RESULTS TABLE")
    print("=" * 80)
    print(f"{'CHECK':<25} {'RESULT':<10} {'EVIDENCE'}")
    print("-" * 80)

    fail_count = 0
    error_count = 0

    for name, result, evidence in results:
        print(f"{name:<25} {result:<10} {evidence[:50]}")
        if result == "FAIL":
            fail_count += 1
        elif result == "ERROR":
            error_count += 1

    print("=" * 80)

    if fail_count > 0 or error_count > 0:
        print(f"VERIFICATION FAILED: {fail_count} failures, {error_count} errors")
        return 1
    else:
        print("VERIFICATION PASSED")
        return 0


if __name__ == "__main__":
    sys.exit(main())
