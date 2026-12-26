"""Performance benchmark for repository scanner.

Measures scanner performance with mocked GitHub responses at different scales.
"""

import sys
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

# Add project root to path for direct script execution
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.github import GitHubClient  # noqa: E402
from app.scanner import RepositoryScanner, ScanConfig  # noqa: E402


def create_mock_commit(index: int, files_count: int):
    """Create a mock commit with specified number of changed files."""
    commit = Mock()
    commit.sha = f"commit{index:04d}"
    commit.author = Mock()
    # Use sequential hours instead of minutes to avoid exceeding 59
    hour = index % 24
    day = 1 + (index // 24)
    commit.author.date = datetime(2024, 1, min(day, 28), hour, 0, 0)

    # Create changed files with patches
    files = []
    for i in range(files_count):
        file = Mock()
        file.filename = f"file{i}.py"
        file.status = "modified"
        file.previous_filename = None

        # Simple patch with one added line containing a credential
        file.patch = f"""--- a/file{i}.py
+++ b/file{i}.py
@@ -1,2 +1,3 @@
 def function():
+    api_key = "test_key_{index:04d}_{i:04d}_1234567890abcdef"
     return True
"""
        files.append(file)

    return commit, files


def benchmark_scan(commit_count: int, files_per_commit: int = 5):
    """Benchmark scanner with specified parameters.

    Args:
        commit_count: Number of commits to simulate
        files_per_commit: Files changed per commit

    Returns:
        Dict with benchmark results
    """
    # Create mock client
    mock_client = Mock(spec=GitHubClient)

    # Create mock commits and files
    commits = []
    commit_details = {}

    for i in range(commit_count):
        commit, files = create_mock_commit(i, files_per_commit)
        commits.append(commit)
        commit_details[commit.sha] = (commit, files)

    # Mock list_commits to return our commits
    mock_client.list_commits.return_value = iter(commits)

    # Mock get_commit to return commit details
    def get_commit_mock(owner, repo, sha):
        return commit_details[sha]

    mock_client.get_commit.side_effect = get_commit_mock

    # Create configuration
    config = ScanConfig(
        owner="testowner",
        repo="testrepo",
        max_commits=commit_count,
    )

    # Run scan and measure time
    scanner = RepositoryScanner(mock_client)

    start_time = time.perf_counter()
    scan_run, findings = scanner.scan_repository(config)
    end_time = time.perf_counter()

    duration = end_time - start_time

    # Calculate metrics from what we have
    # Note: Without statistics return, we approximate candidates from findings
    # since each finding came from a candidate
    total_files = commit_count * files_per_commit
    total_candidates = len(findings)  # Approximation: findings = scored candidates

    commits_per_sec = commit_count / duration if duration > 0 else 0
    files_per_sec = total_files / duration if duration > 0 else 0
    candidates_per_sec = total_candidates / duration if duration > 0 else 0

    return {
        "commits": commit_count,
        "files": total_files,
        "candidates": total_candidates,
        "findings": len(findings),
        "duration_sec": duration,
        "commits_per_sec": commits_per_sec,
        "files_per_sec": files_per_sec,
        "candidates_per_sec": candidates_per_sec,
        "escalations": 0,  # Not available without statistics return
    }


def main():
    """Run performance benchmarks."""
    print("=" * 80)
    print("Repository Scanner Performance Benchmark")
    print("=" * 80)
    print()
    print("Configuration:")
    print("  - Mocked GitHub responses (no network)")
    print("  - 5 changed files per commit")
    print("  - 1 candidate per file (simple patch)")
    print()

    scales = [10, 50, 100]
    results = []

    for commit_count in scales:
        print(f"Running benchmark: {commit_count} commits...")
        result = benchmark_scan(commit_count, files_per_commit=5)
        results.append(result)
        print(f"  Duration: {result['duration_sec']:.3f}s")
        print()

    # Print results table
    print("=" * 80)
    print("BENCHMARK RESULTS")
    print("=" * 80)
    print()
    print(
        f"{'Commits':<10} {'Files':<10} {'Duration':<12} "
        f"{'Commits/sec':<14} {'Files/sec':<14} {'Candidates/sec':<16}"
    )
    print("-" * 80)

    for result in results:
        print(
            f"{result['commits']:<10} "
            f"{result['files']:<10} "
            f"{result['duration_sec']:<12.3f} "
            f"{result['commits_per_sec']:<14.1f} "
            f"{result['files_per_sec']:<14.1f} "
            f"{result['candidates_per_sec']:<16.1f}"
        )

    print()
    print("Observations:")
    print("-" * 80)

    # Check for performance issues
    if len(results) >= 3:
        # Check if performance degrades non-linearly
        ratio_10_50 = (results[1]["duration_sec"] / results[0]["duration_sec"]) / 5
        ratio_50_100 = (results[2]["duration_sec"] / results[1]["duration_sec"]) / 2

        print(f"  - 10->50 commits: {ratio_10_50:.2f}x duration ratio (expected ~1.0 for linear)")
        print(f"  - 50->100 commits: {ratio_50_100:.2f}x duration ratio (expected ~1.0 for linear)")

        if ratio_10_50 > 1.5 or ratio_50_100 > 1.5:
            print("  WARNING: Non-linear performance degradation detected")
        else:
            print("  OK: Performance scales linearly")

    print()
    print("Notes:")
    print("  - No network overhead (mocked responses)")
    print("  - No full-file escalations in this benchmark")
    print("  - Real-world performance will be slower due to API latency")
    print()


if __name__ == "__main__":
    import sys
    from pathlib import Path

    # Add project root to path
    project_root = Path(__file__).parent.parent
    sys.path.insert(0, str(project_root))

    main()
