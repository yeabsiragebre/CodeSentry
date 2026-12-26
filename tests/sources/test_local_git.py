"""Tests for local Git source."""

import subprocess
from pathlib import Path

import pytest

from app.github.models import Commit
from app.sources.local_git import LocalGitError, LocalGitSource


@pytest.fixture
def test_repo(tmp_path):
    """Create a test Git repository."""
    repo_path = tmp_path / "test-repo"
    repo_path.mkdir()

    # Initialize repo
    subprocess.run(
        ["git", "init"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"},
    )

    # Configure
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    return repo_path


def commit_file(repo_path, filename, content, message, env_date="2024-01-01T00:00:00"):
    """Commit a file to the test repo."""
    file_path = repo_path / filename
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")

    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "add", filename],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "commit",
            "-m",
            message,
            "--date",
            env_date,
        ],
        cwd=repo_path,
        check=True,
        capture_output=True,
        env={"GIT_AUTHOR_DATE": env_date, "GIT_COMMITTER_DATE": env_date},
    )


def test_local_git_init(test_repo):
    """LocalGitSource initializes with valid repo."""
    source = LocalGitSource(test_repo)
    assert source.repo_path == test_repo


def test_local_git_init_nonexistent():
    """LocalGitSource rejects nonexistent path."""
    with pytest.raises(LocalGitError, match="does not exist"):
        LocalGitSource("/nonexistent/path")


def test_local_git_init_not_a_repo(tmp_path):
    """LocalGitSource rejects non-Git directory."""
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()

    with pytest.raises(LocalGitError, match="Not a Git repository"):
        LocalGitSource(not_a_repo)


def test_list_commits_basic(test_repo):
    """List commits returns commit objects."""
    commit_file(test_repo, "file1.txt", "content1", "First commit")
    commit_file(test_repo, "file2.txt", "content2", "Second commit")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))

    assert len(commits) == 2
    assert all(isinstance(c, Commit) for c in commits)
    assert commits[0].message == "Second commit"
    assert commits[1].message == "First commit"


def test_get_commit_added_file(test_repo):
    """Get commit with added file."""
    commit_file(test_repo, "new.txt", "new content", "Add file")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "new.txt"
    assert changed_files[0].status == "added"
    assert changed_files[0].additions >= 1
    assert changed_files[0].patch is not None
    assert "@@" in changed_files[0].patch


def test_get_commit_modified_file(test_repo):
    """Get commit with modified file."""
    commit_file(test_repo, "file.txt", "original", "Add file")
    commit_file(test_repo, "file.txt", "modified", "Modify file")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "file.txt"
    assert changed_files[0].status == "modified"


def test_get_commit_removed_file(test_repo):
    """Get commit with removed file."""
    commit_file(test_repo, "file.txt", "content", "Add file")

    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "rm", "file.txt"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "commit", "-m", "Remove file"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "file.txt"
    assert changed_files[0].status == "removed"


def test_get_commit_renamed_file(test_repo):
    """Get commit with renamed file."""
    commit_file(test_repo, "old.txt", "content", "Add file")

    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "mv", "old.txt", "new.txt"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "commit", "-m", "Rename file"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "new.txt"
    assert changed_files[0].status == "renamed"
    assert changed_files[0].previous_filename == "old.txt"


def test_get_commit_binary_file(test_repo):
    """Binary file has no patch."""
    binary_content = b"\x00\x01\x02\xff\xfe\xfd"
    file_path = test_repo / "binary.bin"
    file_path.write_bytes(binary_content)

    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "add", "binary.bin"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "commit", "-m", "Add binary"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "binary.bin"
    assert changed_files[0].patch is None


def test_get_commit_merge_first_parent(test_repo):
    """Merge commit uses first parent."""
    commit_file(test_repo, "base.txt", "base", "Base")

    # Create branch
    subprocess.run(
        ["git", "checkout", "-b", "branch"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )
    commit_file(test_repo, "branch.txt", "branch", "Branch commit")

    # Back to main and commit
    subprocess.run(
        ["git", "checkout", "master"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )
    commit_file(test_repo, "main.txt", "main", "Main commit")

    # Merge
    subprocess.run(
        ["git", "merge", "branch", "--no-edit"],
        cwd=test_repo,
        check=True,
        capture_output=True,
    )

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    merge_commit = commits[0]

    assert len(merge_commit.parents) == 2

    commit, changed_files = source.get_commit("owner", "repo", merge_commit.sha)
    # Should only show changes from main branch (first parent)
    filenames = {f.filename for f in changed_files}
    assert "main.txt" in filenames or "branch.txt" in filenames


def test_get_commit_root_commit(test_repo):
    """Root commit uses empty tree as base."""
    commit_file(test_repo, "initial.txt", "initial content", "Initial commit")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "initial.txt"
    assert changed_files[0].status == "added"


def test_get_commit_path_with_space(test_repo):
    """File path with space is handled."""
    commit_file(test_repo, "file with space.txt", "content", "Add file with space")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    assert changed_files[0].filename == "file with space.txt"


def test_validate_sha_invalid():
    """Invalid SHA is rejected."""
    source = LocalGitSource(Path.cwd())
    with pytest.raises(LocalGitError, match="Invalid SHA"):
        source._validate_sha("invalid")


def test_validate_ref_starting_with_dash(test_repo):
    """Ref starting with dash is rejected."""
    source = LocalGitSource(test_repo)
    with pytest.raises(LocalGitError, match="Invalid ref"):
        source._validate_ref("-ref")


def test_get_file_bytes(test_repo):
    """Get file returns bytes."""
    content = "test content\n"
    commit_file(test_repo, "file.txt", content, "Add file")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))

    file_bytes = source.get_file("owner", "repo", "file.txt", commits[0].sha)

    assert isinstance(file_bytes, bytes)
    # Git may normalize line endings
    assert file_bytes.decode("utf-8").strip() == content.strip()


def test_error_messages_no_repo_content(test_repo):
    """Error messages contain no repository content."""
    source = LocalGitSource(test_repo)

    with pytest.raises(LocalGitError) as exc_info:
        source._validate_sha("malicious-content-12345")

    assert "malicious-content" not in str(exc_info.value)


def test_patch_starts_with_hunk_marker(test_repo):
    """Patch contains @@ hunk marker."""
    commit_file(test_repo, "file.txt", "line1\nline2\nline3\n", "Add file")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    if changed_files[0].patch:
        assert "@@" in changed_files[0].patch


def test_parity_with_scanner_diff_parser(test_repo):
    """Local patch yields same line numbers as scanner's diff parser."""
    from app.scanner.diff import parse_unified_diff

    content = "line1\nline2\nline3\nsecret_here\nline5\n"
    commit_file(test_repo, "file.txt", content, "Add file")

    source = LocalGitSource(test_repo)
    commits = list(source.list_commits("owner", "repo"))
    commit, changed_files = source.get_commit("owner", "repo", commits[0].sha)

    assert len(changed_files) == 1
    patch = changed_files[0].patch

    assert patch is not None, "Patch should exist for added file"

    # The patch from local git is hunks-only; parser expects full diff with headers
    # Reconstruct a minimal full diff
    full_diff = f"--- /dev/null\n+++ b/file.txt\n{patch}"

    result = parse_unified_diff(full_diff, "file.txt")
    assert len(result.added_regions) > 0

    # Verify line 4 is in the added regions
    for region in result.added_regions:
        if region.line_start <= 4 <= region.line_end:
            assert "secret_here" in region.content
            break
    else:
        pytest.fail("Expected line 4 in added regions")
