#!/usr/bin/env python3
"""
Mutation testing harness (X7).
Backs up a file, applies a mutation, runs tests, and always restores the original.
Exit 0 only if the test FAILED and the file is restored byte-identical.
"""

import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
BACKUP_DIR = PROJECT_ROOT / "data" / "mutation_backup"


def main():
    if len(sys.argv) != 5:
        print("Usage: python mutate.py <file> <old> <new> <test-file>", file=sys.stderr)
        print("  file: relative path from project root", file=sys.stderr)
        print("  old: exact string to replace (must match once)", file=sys.stderr)
        print("  new: replacement string", file=sys.stderr)
        print("  test-file: test file to run through tr.py", file=sys.stderr)
        sys.exit(1)

    file_rel = sys.argv[1]
    old_str = sys.argv[2]
    new_str = sys.argv[3]
    test_file = sys.argv[4]

    target_file = PROJECT_ROOT / file_rel
    test_path = PROJECT_ROOT / test_file

    if not target_file.exists():
        print(f"ERROR: Target file not found: {target_file}", file=sys.stderr)
        sys.exit(1)

    if not test_path.exists():
        print(f"ERROR: Test file not found: {test_path}", file=sys.stderr)
        sys.exit(1)

    # Ensure backup directory exists
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    # Read original content
    original_content = target_file.read_bytes()
    original_text = original_content.decode("utf-8")

    # Check that old_str matches exactly once
    count = original_text.count(old_str)
    if count == 0:
        print(f"ERROR: String not found in {file_rel}: {old_str!r}", file=sys.stderr)
        sys.exit(1)
    if count > 1:
        print(
            f"ERROR: String appears {count} times in {file_rel}, must match exactly once",
            file=sys.stderr,
        )
        sys.exit(1)

    # Backup the file
    backup_name = target_file.name + ".backup"
    backup_path = BACKUP_DIR / backup_name
    shutil.copy2(target_file, backup_path)
    print(f"Backed up to: {backup_path}")

    try:
        # Apply mutation
        mutated_text = original_text.replace(old_str, new_str)
        target_file.write_text(mutated_text, encoding="utf-8")
        print(f"Applied mutation to {file_rel}")
        print(f"  Old: {old_str!r}")
        print(f"  New: {new_str!r}")
        print()

        # Run the test through tr.py
        print(f"Running test: {test_file}")
        tr_script = PROJECT_ROOT / "scripts" / "tr.py"
        result = subprocess.run(
            [
                sys.executable,
                str(tr_script),
                "--",
                "python",
                "-m",
                "pytest",
                "-xvs",
                str(test_path),
            ],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
            timeout=300,
            stdin=subprocess.DEVNULL,
        )

        print(result.stdout)
        if result.stderr:
            print(result.stderr, file=sys.stderr)

        # Check if tr.py itself failed (usage error)
        if (
            "usage: python scripts/tr.py" in result.stdout
            or "usage: python scripts/tr.py" in result.stderr
        ):
            # tr.py failed, we can't determine if the test would have failed
            # Treat this as an error condition
            raise RuntimeError("tr.py failed - cannot run test")

        test_failed = result.returncode != 0

    finally:
        # Always restore the original file
        target_file.write_bytes(original_content)
        print()
        print(f"Restored {file_rel}")

    # Verify restoration
    restored_content = target_file.read_bytes()
    if restored_content != original_content:
        print("ERROR: File not restored byte-identical!", file=sys.stderr)
        sys.exit(1)

    # Check git diff (must be empty)
    diff_result = subprocess.run(
        ["git", "diff", "--stat", "--", file_rel], capture_output=True, text=True, cwd=PROJECT_ROOT
    )

    print()
    print(f"git diff --stat -- {file_rel}")
    if diff_result.stdout.strip():
        print(diff_result.stdout)
        print("ERROR: git diff shows changes after restore!", file=sys.stderr)
        sys.exit(1)
    else:
        print("(empty - file restored)")

    print()
    if test_failed:
        print("SUCCESS: Mutation killed by test (test failed as expected)")
        sys.exit(0)
    else:
        print("FAILURE: Mutation survived (test passed despite mutation)")
        sys.exit(1)


if __name__ == "__main__":
    main()
