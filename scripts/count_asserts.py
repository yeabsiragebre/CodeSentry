"""Count assertions and test functions per revision of a file."""

import subprocess
import sys


def count_asserts_and_tests(revision: str, filepath: str) -> tuple[int, int]:
    """Count 'assert ' lines and 'def test_' lines in a file at a revision.

    Args:
        revision: Git revision (commit hash, branch, etc.)
        filepath: Path to file relative to repo root

    Returns:
        Tuple of (assert_count, test_count)
    """
    try:
        # Get file content at revision
        result = subprocess.run(
            ["git", "show", f"{revision}:{filepath}"], capture_output=True, text=True, check=True
        )
        content = result.stdout

        # Count assertions and test functions
        assert_count = sum(1 for line in content.split("\n") if "assert " in line)
        test_count = sum(1 for line in content.split("\n") if line.strip().startswith("def test_"))

        return assert_count, test_count
    except subprocess.CalledProcessError as e:
        print(f"Error getting file at revision {revision}: {e.stderr}")
        return 0, 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python count_asserts.py <revision> <filepath>")
        sys.exit(1)

    revision = sys.argv[1]
    filepath = sys.argv[2]

    assert_count, test_count = count_asserts_and_tests(revision, filepath)
    print(f"{revision}: {assert_count} assertions, {test_count} tests")
