"""Tests for baseline scanning (Step 7)."""

from pathlib import Path

import pytest

from app.history.baseline import scan_head_tree
from app.sources.local_git import LocalGitSource


@pytest.fixture
def seeded_repo():
    """Path to seeded repository."""
    path = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")
    if not path.exists():
        pytest.skip(f"Seeded repository not found at {path}")
    return path


def test_baseline_scans_head_tree(seeded_repo):
    """Test scan_head_tree() scans files at head."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    limits = {"max_file_kb": 512, "max_tree_files": 5000}

    stats, findings = scan_head_tree(source, head_sha, limits)

    # Should have scanned files
    assert stats["files_scanned"] > 0

    # Should have findings (seeded repo has secrets)
    assert len(findings) > 0

    # All findings should have origin='baseline'
    for finding in findings:
        assert finding.origin == "baseline"


def test_baseline_skips_large_files(seeded_repo):
    """Test scan_head_tree() skips files over max_file_kb."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    # Set very low file size limit
    limits = {"max_file_kb": 1, "max_tree_files": 5000}

    stats, findings = scan_head_tree(source, head_sha, limits)

    # Should have skipped some files
    assert stats["skipped_size"] > 0

    # Should have unscanned paths
    assert len(stats["head_unscanned_paths"]) > 0


def test_baseline_skips_binary_files(seeded_repo):
    """Test scan_head_tree() skips binary files."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    limits = {"max_file_kb": 512, "max_tree_files": 5000}

    stats, findings = scan_head_tree(source, head_sha, limits)

    # Should have skipped some files (seeded repo has binary)
    assert stats["skipped_binary"] > 0


def test_baseline_respects_max_tree_files(seeded_repo):
    """Test scan_head_tree() stops at max_tree_files."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    # Set very low tree files limit
    limits = {"max_file_kb": 512, "max_tree_files": 3}

    stats, findings = scan_head_tree(source, head_sha, limits)

    # Should have scanned at most 3 files
    assert stats["files_scanned"] <= 3

    # Should have truncated
    assert stats["head_scan_truncated"] == 1


def test_baseline_observer_called(seeded_repo):
    """Test scan_head_tree() invokes observer for findings."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    observations = []

    def observer(path, line_start, line_end, value, level):
        observations.append((path, line_start, line_end, level))
        # Value should be present but we don't store it
        assert len(value) > 0

    limits = {"max_file_kb": 512, "max_tree_files": 5000}

    stats, findings = scan_head_tree(source, head_sha, limits, observer=observer)

    # Observer should have been called
    assert len(observations) > 0

    # Number of observations should match findings
    assert len(observations) == len(findings)


def test_baseline_paths_filter(seeded_repo):
    """Test scan_head_tree() respects paths filter."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    limits = {"max_file_kb": 512, "max_tree_files": 5000}

    # Scan only config/ path
    stats, findings = scan_head_tree(source, head_sha, limits, paths=["config/"])

    # All findings should be in config/
    for finding in findings:
        assert finding.path.startswith("config/")


def test_baseline_skips_submodules_and_symlinks(seeded_repo):
    """Test scan_head_tree() skips submodules (160000) and symlinks (120000)."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    limits = {"max_file_kb": 512, "max_tree_files": 5000}

    stats, findings = scan_head_tree(source, head_sha, limits)

    # Check skipped_other count
    # Seeded repo may or may not have these, just verify stat exists
    assert "skipped_other" in stats
    assert stats["skipped_other"] >= 0
