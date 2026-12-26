"""Count tests collected per directory."""

import subprocess
import sys
from collections import defaultdict
from pathlib import Path


def main():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        capture_output=True,
        text=True,
    )

    dir_counts = defaultdict(int)
    test_files = set()

    for line in result.stdout.splitlines():
        if "::" in line:
            # Extract path from lines like: tests/detection/test_foo.py::test_bar
            test_path_str = line.split("::")[0]
            test_path = Path(test_path_str)
            if test_path.suffix == ".py":
                test_files.add(test_path)
                parent = test_path.parent
                dir_counts[str(parent)] += 1

    print(f"Total test files: {len(test_files)}")
    print("\nTests by directory:")
    for directory in sorted(dir_counts.keys()):
        print(f"  {directory}: {dir_counts[directory]} tests")


if __name__ == "__main__":
    main()
