"""Measure performance shape for large file analysis.

Times analyze_content on different sizes of S17 large file.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.detection.pipeline import analyze_content
from app.sources.local_git import LocalGitSource


def time_analysis(content: str, size_name: str, iterations: int = 3) -> float:
    """Time analyze_content multiple times and return median."""
    times = []
    for _ in range(iterations):
        start = time.perf_counter()
        analyze_content(content, "large_blob.txt")
        elapsed = time.perf_counter() - start
        times.append(elapsed)

    times.sort()
    return times[1]  # Median of 3


def main():
    # Load S17 file
    repo_path = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")
    source = LocalGitSource(repo_path)

    s17_commit = "1a20a36002f0b2eab1a7cfbbc71922c905a3fe41"
    s17_path = "data/large_blob.txt"

    file_bytes = source.get_file("owner", "repo", s17_path, s17_commit)
    full_content = file_bytes.decode("utf-8")
    lines = full_content.split("\n")

    print(f"Total lines in S17: {len(lines)}")
    print()

    sizes = [2000, 5000, 10000, 20000]
    results = []

    for size in sizes:
        if size > len(lines):
            print(f"Size {size}: Skipped (file has only {len(lines)} lines)")
            continue

        content = "\n".join(lines[:size])
        median_time = time_analysis(content, f"{size} lines")
        results.append((size, median_time))
        print(f"Size {size:5d} lines: {median_time:7.3f} seconds (median of 3)")

    print()
    print("Seconds per 1000 lines:")
    for i, (size, elapsed) in enumerate(results):
        per_1000 = (elapsed / size) * 1000
        print(f"  {size:5d} lines: {per_1000:6.3f} seconds/1000 lines")

    # Check growth
    if len(results) >= 2:
        print()
        first_rate = (results[0][1] / results[0][0]) * 1000
        last_rate = (results[-1][1] / results[-1][0]) * 1000
        ratio = last_rate / first_rate
        if ratio > 1.5:
            print(f"Growth: WORSE than linear (ratio {ratio:.2f})")
        else:
            print(f"Growth: Linear or sub-linear (ratio {ratio:.2f})")


if __name__ == "__main__":
    main()
