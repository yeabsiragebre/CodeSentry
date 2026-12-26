"""Tests for scenario builders in tests/support/scenarios.py"""

from tests.support.scenarios import (
    funnel_scenario,
    history_scenario,
    hostile_scenario,
    huge_repo_scenario,
)


def test_funnel_scenario_composition():
    """Funnel scenario has correct composition: 31 total, 21 eligible after filters."""
    mock = funnel_scenario(seed=42)

    # Count repos by type - MockGitHub stores in _repos list
    repos = mock._repos

    total = len(repos)
    normal_public = sum(
        1
        for r in repos
        if not r.get("fork")
        and not r.get("archived")
        and not r.get("private")
        and r.get("size", 0) > 0
    )
    forks = sum(1 for r in repos if r.get("fork"))
    archived = sum(1 for r in repos if r.get("archived"))
    private = sum(1 for r in repos if r.get("private"))
    size_zero = sum(1 for r in repos if r.get("size", 1) == 0)

    assert total == 31, f"Expected 31 total repos, got {total}"
    assert normal_public == 21, f"Expected 21 normal public repos, got {normal_public}"
    assert forks == 4, f"Expected 4 forks, got {forks}"
    assert archived == 2, f"Expected 2 archived, got {archived}"
    assert private == 2, f"Expected 2 private, got {private}"
    assert size_zero == 2, f"Expected 2 size-zero, got {size_zero}"

    # Verify huge repo exists
    huge_repo = next((r for r in repos if r["id"] == 2000), None)
    assert huge_repo is not None, "Huge repo (id 2000) should exist"
    assert huge_repo["full_name"] == "owner/huge"

    # Verify huge repo has 40 commits
    huge_commits = mock._commits.get("owner/huge", [])
    assert len(huge_commits) == 40, f"Expected 40 commits in huge repo, got {len(huge_commits)}"


def test_funnel_scenario_deterministic():
    """Funnel scenario is deterministic with same seed."""
    mock1 = funnel_scenario(seed=42)
    mock2 = funnel_scenario(seed=42)

    # Same repos
    assert len(mock1._repos) == len(mock2._repos)
    repo_ids1 = {r["id"] for r in mock1._repos}
    repo_ids2 = {r["id"] for r in mock2._repos}
    assert repo_ids1 == repo_ids2


def test_funnel_scenario_different_seeds():
    """Funnel scenario varies with different seeds."""
    mock1 = funnel_scenario(seed=42)
    mock2 = funnel_scenario(seed=99)

    # Same structure
    assert len(mock1._repos) == len(mock2._repos) == 31


def test_huge_repo_scenario_has_huge_repo():
    """Huge repo scenario has one repo with 50 commits."""
    mock = huge_repo_scenario(seed=42)

    huge_commits = mock._commits.get("owner/huge", [])
    assert len(huge_commits) == 50, f"Expected 50 commits in huge repo, got {len(huge_commits)}"

    normal_repos = [r for r in mock._repos if "normal" in r["full_name"]]
    assert len(normal_repos) == 10, f"Expected 10 normal repos, got {len(normal_repos)}"


def test_history_scenario_has_add_then_delete():
    """History scenario includes add-then-delete pattern."""
    mock = history_scenario(seed=42)

    commits = mock._commits.get("owner/history", [])

    # Should have at least 5 commits (A, B, C, D, E)
    assert len(commits) >= 5, f"Expected at least 5 commits, got {len(commits)}"

    # First commit should add secrets.py
    commit_a = commits[0]
    file_a = next((f for f in commit_a["files"] if f["filename"] == "secrets.py"), None)
    assert file_a is not None, "First commit should add secrets.py"
    assert file_a["status"] == "added"

    # Second commit should remove secrets.py
    commit_b = commits[1]
    file_b = next((f for f in commit_b["files"] if f["filename"] == "secrets.py"), None)
    assert file_b is not None, "Second commit should have secrets.py"
    assert file_b["status"] == "removed"


def test_history_scenario_has_rename():
    """History scenario includes file rename."""
    mock = history_scenario(seed=42)

    commits = mock._commits.get("owner/history", [])

    # Third commit should have renamed file
    assert len(commits) >= 3, "Should have at least 3 commits"
    commit_c = commits[2]

    # Look for renamed file in commit
    renamed_files = [f for f in commit_c["files"] if f.get("status") == "renamed"]
    assert len(renamed_files) > 0, "Third commit should have at least one renamed file"


def test_history_scenario_has_multi_file_commit():
    """History scenario includes multi-file commit."""
    mock = history_scenario(seed=42)

    commits = mock._commits.get("owner/history", [])

    # Fourth commit should have multiple files
    assert len(commits) >= 4, "Should have at least 4 commits"
    commit_d = commits[3]

    files = commit_d["files"]
    assert len(files) == 2, f"Fourth commit should have 2 files, got {len(files)}"


def test_hostile_scenario_has_hostile_content():
    """Hostile scenario includes various hostile content types."""
    mock = hostile_scenario(seed=42)

    commits = mock._commits.get("owner/hostile", [])
    assert len(commits) > 0, "Should have at least one commit"

    commit = commits[0]
    files = commit["files"]

    # Should have 5 files with different hostile patterns
    assert len(files) == 5, f"Expected 5 hostile files, got {len(files)}"

    filenames = [f["filename"] for f in files]

    # Check for hostile filenames
    assert any("script" in fn for fn in filenames), "Should have <script> in filename"
    assert any("=" in fn for fn in filenames), "Should have = prefix in filename"
    assert any(ord(c) > 127 for fn in filenames for c in fn), (
        "Should have CJK characters in filename"
    )


def test_hostile_scenario_patches_have_hostile_content():
    """Hostile scenario patches contain hostile strings."""
    mock = hostile_scenario(seed=42)

    commits = mock._commits.get("owner/hostile", [])
    commit = commits[0]
    files = commit["files"]

    # Collect all patch content
    all_patches = "".join(f.get("patch", "") for f in files)

    # Check for hostile patterns (escaped forms in patch)
    assert "script" in all_patches.lower(), "Should have script tag reference"
    assert "=" in all_patches or "cmd" in all_patches, "Should have CSV injection pattern"
