"""Compare test function counts between two git revisions."""

import subprocess
import sys
from pathlib import Path


def count_tests_at_revision(revision, repo_root):
    """Count 'def test_' lines in each test file at a given revision."""
    result = subprocess.run(
        ["git", "grep", "-c", "def test_", revision, "--", "tests/"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    counts = {}
    if result.returncode == 0:
        for line in result.stdout.strip().split("\n"):
            if line:
                parts = line.split(":")
                if len(parts) == 3:
                    _, file_path, count = parts
                    counts[file_path] = int(count)

    return counts


def main():
    if len(sys.argv) != 3:
        print("Usage: python compare_test_defs.py REV_A REV_B")
        sys.exit(1)

    rev_a = sys.argv[1]
    rev_b = sys.argv[2]
    repo_root = Path(__file__).parent.parent

    print(f"Comparing test counts: {rev_a} vs {rev_b}")
    print()

    counts_a = count_tests_at_revision(rev_a, repo_root)
    counts_b = count_tests_at_revision(rev_b, repo_root)

    # Find files with decreased counts
    all_files = set(counts_a.keys()) | set(counts_b.keys())

    decreased = []
    for file_path in sorted(all_files):
        count_a = counts_a.get(file_path, 0)
        count_b = counts_b.get(file_path, 0)

        if count_b < count_a:
            decreased.append((file_path, count_a, count_b))

    if decreased:
        print("Files with decreased test counts:")
        for file_path, count_a, count_b in decreased:
            print(f"  {file_path}: {count_a} -> {count_b} (lost {count_a - count_b})")
    else:
        print("No files with decreased test counts.")

    print()

    total_a = sum(counts_a.values())
    total_b = sum(counts_b.values())

    print("Total test functions:")
    print(f"  {rev_a}: {total_a}")
    print(f"  {rev_b}: {total_b}")
    print(f"  Change: {total_b - total_a:+d}")

    if decreased:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
