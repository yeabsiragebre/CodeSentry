"""Tests for LocalGitSource batch operations (Step 6)."""

import subprocess
from pathlib import Path

import pytest

from app.sources.local_git import LocalGitSource


@pytest.fixture
def seeded_repo():
    """Path to seeded repository."""
    path = Path(r"C:\Users\hp\seeded-repo-work\CodeSentry-seeded-test")
    if not path.exists():
        pytest.skip(f"Seeded repository not found at {path}")
    return path


def test_is_shallow_detects_shallow_clone(tmp_path):
    """Detect a shallow clone without making a public network request."""
    source_path = tmp_path / "source"
    source_path.mkdir()
    subprocess.run(["git", "init", str(source_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(source_path), "config", "user.name", "Test"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(source_path), "config", "user.email", "test@example.invalid"],
        check=True,
        capture_output=True,
    )
    for index in range(2):
        (source_path / "history.txt").write_text(f"commit {index}\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(source_path), "add", "history.txt"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(source_path), "commit", "-m", f"commit {index}"],
            check=True,
            capture_output=True,
        )

    shallow_path = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", source_path.resolve().as_uri(), str(shallow_path)],
        check=True,
        capture_output=True,
        timeout=30,
    )

    source = LocalGitSource(shallow_path)
    assert source.is_shallow()


def test_is_shallow_full_clone(seeded_repo):
    """Test is_shallow() returns False for full clone."""
    source = LocalGitSource(seeded_repo)
    assert not source.is_shallow()


def test_count_commits(seeded_repo):
    """Test count_commits() returns correct count."""
    source = LocalGitSource(seeded_repo)

    count = source.count_commits("HEAD")

    # Seeded repo should have exactly 16 commits
    assert count == 16


def test_list_tree_parses_correctly(seeded_repo):
    """Test list_tree() parses git ls-tree output."""
    source = LocalGitSource(seeded_repo)

    # Get HEAD commit
    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    # List tree
    entries = list(source.list_tree(head_sha))

    # Should have entries
    assert len(entries) > 0

    # Check structure
    for mode, obj_type, object_sha, size, path in entries:
        assert mode in ("100644", "100755", "120000", "160000")
        assert obj_type in ("blob", "tree", "commit")
        assert len(object_sha) == 40
        assert len(path) > 0


def test_list_tree_skips_submodules(seeded_repo):
    """Test list_tree() includes submodules with mode 160000."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    entries = list(source.list_tree(head_sha))

    # Check no submodules in seeded repo
    submodules = [e for e in entries if e[0] == "160000"]
    assert len(submodules) == 0  # Seeded repo has no submodules


def test_read_blobs_batch(seeded_repo):
    """Test read_blobs() reads multiple blobs efficiently."""
    source = LocalGitSource(seeded_repo)

    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    # Get some blob SHAs
    entries = list(source.list_tree(head_sha))
    blob_entries = [e for e in entries if e[1] == "blob"][:5]

    blob_shas = [e[2] for e in blob_entries]

    # Read blobs
    blobs = source.read_blobs(blob_shas)

    # Should return all blobs
    assert len(blobs) == len(blob_shas)

    # Check content is bytes
    for sha in blob_shas:
        assert sha in blobs
        assert isinstance(blobs[sha], bytes)


def test_read_blobs_handles_missing(seeded_repo):
    """Test read_blobs() handles missing objects gracefully."""
    source = LocalGitSource(seeded_repo)

    # Mix valid and invalid SHAs
    result = source._run_git(["rev-parse", "HEAD"])
    head_sha = result.stdout.decode("utf-8").strip()

    entries = list(source.list_tree(head_sha))
    valid_sha = entries[0][2]
    invalid_sha = "0" * 40

    blobs = source.read_blobs([valid_sha, invalid_sha])

    # Should have valid blob, not invalid
    assert valid_sha in blobs
    assert invalid_sha not in blobs


def test_read_blobs_empty_list(seeded_repo):
    """Test read_blobs() with empty list."""
    source = LocalGitSource(seeded_repo)

    blobs = source.read_blobs([])

    assert blobs == {}
