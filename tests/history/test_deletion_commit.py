"""Test for deletion-commit bug fix."""

import random
import subprocess

import pytest

from app.history.investigate import investigate_history
from app.storage.db import connect


@pytest.mark.v4_mandatory
def test_deletion_commit_handling(tmp_path):
    """Test that deleted files are handled correctly in commit history."""
    # Create test repo
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    # Initialize git
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Commit 1: Initial file
    (repo_path / "README.md").write_text("Initial commit\n")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Commit 2: Add file with secret
    rng = random.Random(12345)
    deleted_secret = f"ghp_{''.join(rng.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=30))}"
    (repo_path / "config.py").write_text(f'API_KEY = "{deleted_secret}"\n')
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add secret"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    commit2_sha = (
        subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )

    # Commit 3: Delete the file
    (repo_path / "config.py").unlink()
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Delete config"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Commit 4: Add another file with a different secret (kept at head)
    kept_secret = f"ghp_{''.join(rng.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=30))}"
    (repo_path / "settings.py").write_text(f'TOKEN = "{kept_secret}"\n')
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Add settings"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Run investigation
    db_path = tmp_path / "test.db"
    investigate_history(repo_path, db_path, max_commits=10, max_seconds=30)

    # Check results
    conn = connect(str(db_path))

    # Investigation should be COMPLETED with commits_failed = 0
    cursor = conn.execute(
        "SELECT status, commits_failed FROM investigations WHERE investigation_id = 1"
    )
    status, commits_failed = cursor.fetchone()
    assert status == "COMPLETED", f"Expected COMPLETED, got {status}"
    assert commits_failed == 0, f"Expected commits_failed=0, got {commits_failed}"

    # Should have exposures
    cursor = conn.execute(
        "SELECT state, first_seen_commit, last_seen_commit, present_at_head FROM exposures WHERE superseded = 0"
    )
    exposures = cursor.fetchall()

    # Find deleted secret exposure
    deleted_exp = None
    kept_exp = None
    for state, first_seen, last_seen, at_head in exposures:
        if state == "historically_exposed":
            deleted_exp = (state, first_seen, last_seen, at_head)
        elif state == "currently_exposed":
            kept_exp = (state, first_seen, last_seen, at_head)

    assert deleted_exp is not None, "Expected historically_exposed exposure for deleted secret"
    assert deleted_exp[1] == commit2_sha, f"Expected first_seen={commit2_sha}, got {deleted_exp[1]}"
    assert deleted_exp[2] == commit2_sha, f"Expected last_seen={commit2_sha}, got {deleted_exp[2]}"
    assert deleted_exp[3] == 0, "Deleted secret should not be present_at_head"

    assert kept_exp is not None, "Expected currently_exposed exposure for kept secret"
    assert kept_exp[3] == 1, "Kept secret should be present_at_head"

    conn.close()
