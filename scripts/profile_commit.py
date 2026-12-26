"""Profile commit scanning to identify performance bottlenecks.

Runs the local scan path over 3 commits of the seeded repo with cProfile,
prints the top 12 functions by cumulative time, and counts subprocess.run
calls per commit.
"""

import cProfile
import io
import pstats
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.detection.pipeline import analyze_content
from app.sources.local_git import LocalGitSource


def count_subprocess_calls():
    """Wrap subprocess.run to count calls."""
    original_run = subprocess.run
    call_count = {"total": 0, "per_commit": []}

    def wrapped_run(*args, **kwargs):
        call_count["total"] += 1
        return original_run(*args, **kwargs)

    return wrapped_run, call_count


def scan_commits(repo_path: Path, num_commits: int = 3):
    """Scan the first N commits using LocalGitSource."""
    source = LocalGitSource(repo_path)

    # Get first N commits
    commits_iter = source.list_commits("local", "repo", sha="HEAD")
    commits = []
    for commit in commits_iter:
        commits.append(commit)
        if len(commits) >= num_commits:
            break

    print(f"Scanning {len(commits)} commits from {repo_path}")

    for i, commit in enumerate(commits, 1):
        commit_sha = commit.sha
        print(f"\n[{i}/{len(commits)}] Processing {commit_sha[:8]}...")

        # Get commit with changed files
        commit_data, changed_files = source.get_commit("local", "repo", commit_sha)

        for changed_file in changed_files:
            # Get file content
            file_obj = source.get_file("local", "repo", changed_file.filename, ref=commit_sha)
            if file_obj and hasattr(file_obj, "content"):
                # Analyze content
                results = analyze_content(file_obj.content, changed_file.filename)
                if results:
                    print(f"  {changed_file.filename}: {len(results)} candidates")


def main():
    """Run profiling."""
    seeded_repo = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")

    if not seeded_repo.exists():
        print(f"ERROR: Repository not found: {seeded_repo}")
        return 1

    # Set up subprocess call counting
    wrapped_run, call_count = count_subprocess_calls()

    # Profile the scan
    profiler = cProfile.Profile()

    with patch("subprocess.run", side_effect=wrapped_run):
        profiler.enable()
        scan_commits(seeded_repo, num_commits=3)
        profiler.disable()

    # Print results
    print("\n" + "=" * 80)
    print("PROFILING RESULTS")
    print("=" * 80)

    # Get stats
    s = io.StringIO()
    ps = pstats.Stats(profiler, stream=s)
    ps.sort_stats("cumulative")
    ps.print_stats(12)

    print(s.getvalue())

    print("\n" + "=" * 80)
    print("SUBPROCESS CALL COUNT")
    print("=" * 80)
    print(f"Total subprocess.run calls: {call_count['total']}")
    print(f"Calls per commit (avg): {call_count['total'] / 3:.1f}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
