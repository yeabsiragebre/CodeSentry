"""Repeat a pytest command N times and report results."""

import subprocess
import sys


def main():
    if len(sys.argv) < 3:
        print("Usage: python repeat_tests.py N PATH...")
        print("Example: python repeat_tests.py 3 tests\\history")
        sys.exit(1)

    n = int(sys.argv[1])
    paths = sys.argv[2:]

    print(f"Running pytest {n} times on {' '.join(paths)}")
    print()

    all_passed = True
    for i in range(1, n + 1):
        print(f"=== Run {i}/{n} ===")
        result = subprocess.run(
            [sys.executable, "-m", "pytest"] + paths + ["-q", "-p", "no:cacheprovider"],
            capture_output=True,
            text=True,
        )

        # Print summary line
        for line in result.stdout.splitlines():
            if "passed" in line or "failed" in line or "error" in line:
                print(f"Run {i}: {line.strip()}")
                break

        # Check for failures or skipped mandatory tests
        if result.returncode != 0:
            all_passed = False
            print(f"Run {i}: FAILED (exit code {result.returncode})")
        elif "error" in result.stdout.lower():
            all_passed = False
            print(f"Run {i}: ERRORS DETECTED")
        elif "-m v4_mandatory" in " ".join(sys.argv) and "skipped" in result.stdout:
            # Check if mandatory tests were skipped
            for line in result.stdout.splitlines():
                if "skipped" in line.lower() and "v4_mandatory" not in line:
                    continue
                if "SKIPPED" in line and "v4_mandatory" in result.stdout:
                    all_passed = False
                    print(f"Run {i}: Mandatory test skipped")
                    break

        print()

    print(f"=== Summary: {n} runs ===")
    if all_passed:
        print("All runs passed")
        sys.exit(0)
    else:
        print("Some runs failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
