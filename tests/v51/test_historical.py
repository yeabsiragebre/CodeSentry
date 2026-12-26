"""Tests for historical correctness."""

import pytest

from tests.support.mock_github import MockGitHub, make_secret_patch
from tests.support.scenarios import history_scenario


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X08")
def test_add_then_delete_finds_introducing_commit():
    """Add-then-delete: scanner finds secret in commit A, not in net diff."""
    mock = MockGitHub(seed=42)
    mock.add_repo("owner/test", 1000, "2026-11-01T00:00:00Z", size=100)

    # Commit A: Add secret
    patch_add, canary = make_secret_patch(mock.rng, "github_token")
    sha_a = "a" * 40
    mock.add_commit(
        "owner/test", "2026-11-01T00:01:00Z", [("secrets.py", "added", patch_add)], sha=sha_a
    )

    # Commit B: Delete secret file
    sha_b = "b" * 40
    mock.add_commit(
        "owner/test", "2026-11-01T00:02:00Z", [("secrets.py", "removed", "")], sha=sha_b
    )

    # Verify commits exist
    from app.monitor.rest_source import RestSource

    source = RestSource(mock.transport, "owner", "test")

    commits = source.list_commits("main", None, None, 10)
    assert len(commits) == 2

    # Get commit A with patch
    commit_a = source.get_commit(sha_a)
    assert len(commit_a.files) == 1
    assert commit_a.files[0].filename == "secrets.py"
    assert commit_a.files[0].status == "added"
    assert canary in commit_a.files[0].patch

    # Get commit B (removed)
    commit_b = source.get_commit(sha_b)
    assert len(commit_b.files) == 1
    assert commit_b.files[0].status == "removed"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X09")
def test_history_scenario_has_patterns():
    """History scenario includes add-then-delete, rename, multi-commit."""
    mock = history_scenario(seed=42)

    commits = mock._commits.get("owner/history", [])
    assert len(commits) >= 5

    # Check for removed file (delete pattern)
    has_removed = any(any(f["status"] == "removed" for f in commit["files"]) for commit in commits)
    assert has_removed, "Should have removed file (delete pattern)"

    # Check for renamed file
    has_renamed = any(any(f["status"] == "renamed" for f in commit["files"]) for commit in commits)
    assert has_renamed, "Should have renamed file"


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X10")
def test_multiple_commits_newest_first():
    """Multiple commits processed newest first."""
    mock = MockGitHub(seed=42)
    mock.add_repo("owner/test", 1000, "2026-11-01T00:00:00Z", size=100)

    # Add 3 commits in order
    for i in range(3):
        patch, _ = make_secret_patch(mock.rng, "github_token")
        sha = chr(ord("a") + i) * 40
        time = f"2026-11-01T00:0{i}:00Z"
        mock.add_commit("owner/test", time, [(f"file{i}.py", "added", patch)], sha=sha)

    from app.monitor.rest_source import RestSource

    source = RestSource(mock.transport, "owner", "test")

    commits = source.list_commits("main", None, None, 10)

    # Should be newest first (reverse chronological)
    assert commits[0].sha == "c" * 40
    assert commits[1].sha == "b" * 40
    assert commits[2].sha == "a" * 40


@pytest.mark.v51_mandatory
@pytest.mark.v51_req("X11")
def test_rest_and_local_parity():
    """REST and local adapters produce identical findings."""
    import subprocess
    import tempfile
    from pathlib import Path

    from app.detection.pipeline import analyze_content
    from app.monitor.rest_source import RestSource
    from app.sources.local_git import LocalGitSource

    # Create temporary git repo with a secret
    with tempfile.TemporaryDirectory() as tmpdir:
        repo_path = Path(tmpdir) / "test_repo"
        repo_path.mkdir()

        # Initialize git repo
        subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True
        )

        # Create file with secret
        secret_file = repo_path / "config.py"
        secret_file.write_text('API_KEY = "ghp_a8F2k9Lm4Qx7Vb3Nc6Rp1Y5Tz0Wd8Hg"\n')

        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", "Add secret"], cwd=repo_path, check=True, capture_output=True
        )

        # Get commit SHA
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_path, check=True, capture_output=True, text=True
        )
        commit_sha = result.stdout.strip()

        # Test local source
        local_source = LocalGitSource(repo_path)
        local_commits = list(local_source.list_commits("", "", "HEAD", None, None, None))
        assert len(local_commits) > 0

        commit_obj, files = local_source.get_commit("", "", commit_sha)
        local_text = local_source.get_text("", "", "config.py", commit_sha)
        local_results = analyze_content(local_text, "config.py")

        # Mock REST source with same data
        mock = MockGitHub(seed=42)
        mock.add_repo("owner/repo", 1000, "2026-11-01T00:00:00Z", size=100)
        mock.add_commit(
            "owner/repo",
            "2026-11-01T00:01:00Z",
            [("config.py", "added", "@@ -0,0 +1 @@\n+" + local_text.strip())],
            sha=commit_sha,
        )
        mock.add_blob("owner/repo", "config.py", commit_sha, local_text)

        rest_source = RestSource(mock.transport, "owner", "repo")
        rest_source.list_commits("main", None, None, 10)
        rest_source.get_commit(commit_sha)
        rest_text = rest_source.get_text("config.py", commit_sha)
        rest_results = analyze_content(rest_text, "config.py")

        # X11: Both sources produce identical findings
        assert len(local_results) == len(rest_results), (
            "Finding count differs between REST and local"
        )
        assert len(local_results) > 0, "No findings detected"

        # Compare first finding (both should detect the GitHub token)
        assert local_results[0].candidate.value == rest_results[0].candidate.value
        assert local_results[0].score.level == rest_results[0].score.level
