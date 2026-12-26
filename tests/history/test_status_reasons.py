"""Test for status reasons."""

import subprocess
from pathlib import Path

import pytest

from app.history.investigate import investigate_history
from app.storage.db import connect


@pytest.mark.v4_mandatory
def test_shallow_clone_status_reason(tmp_path):
    """Test that shallow clone results in PARTIAL status with reason SHALLOW."""
    # Create test repo
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Create commits
    for i in range(5):
        (repo_path / f"file{i}.txt").write_text(f"Content {i}\n")
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", f"Commit {i}"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

    # Clone shallowly
    shallow_path = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "2", Path(repo_path).as_uri(), str(shallow_path)],
        check=True,
        capture_output=True,
    )

    # Verify shallow
    result = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        cwd=shallow_path,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "true", "Expected shallow repository"

    # Run investigation
    db_path = tmp_path / "test.db"
    investigate_history(shallow_path, db_path, max_commits=10, max_seconds=30)

    # Check status and reason
    conn = connect(str(db_path))
    cursor = conn.execute(
        "SELECT i.status, i.is_shallow, i.limit_hit, r.status, r.reason "
        "FROM investigations i "
        "JOIN run_repositories r ON i.run_id = r.run_id "
        "WHERE i.investigation_id = 1"
    )
    inv_status, is_shallow, limit_hit, run_status, reason = cursor.fetchone()

    assert inv_status == "PARTIAL", f"Expected PARTIAL, got {inv_status}"
    assert is_shallow == 1, f"Expected is_shallow=1, got {is_shallow}"
    assert run_status == "PARTIAL", f"Expected run status PARTIAL, got {run_status}"
    assert reason == "SHALLOW", f"Expected reason SHALLOW, got {reason}"

    conn.close()


@pytest.mark.v4_mandatory
def test_failed_commit_status_reason(tmp_path):
    """Test that failed commit results in PARTIAL status with reason COMMITS_FAILED."""
    # Create test repo
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Create commits
    for i in range(3):
        (repo_path / f"file{i}.txt").write_text(f"Content {i}\n")
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", f"Commit {i}"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

    # Inject scanner exception
    from app.detection.pipeline import analyze_content

    call_count = [0]
    original = analyze_content

    def failing_analyze(content, path):
        call_count[0] += 1
        if call_count[0] == 2:
            raise RuntimeError("Injected scanner exception")
        return original(content, path)

    import app.history.investigate as inv_module

    inv_module.analyze_content = failing_analyze

    try:
        db_path = tmp_path / "test.db"
        try:
            investigate_history(repo_path, db_path, max_commits=10, max_seconds=30)
        except Exception:
            pass

        # Check status and reason
        conn = connect(str(db_path))
        cursor = conn.execute(
            "SELECT i.status, i.commits_failed, i.limit_hit, r.status, r.reason "
            "FROM investigations i "
            "JOIN run_repositories r ON i.run_id = r.run_id "
            "WHERE i.investigation_id = 1"
        )
        inv_status, commits_failed, limit_hit, run_status, reason = cursor.fetchone()

        assert inv_status == "PARTIAL", f"Expected PARTIAL, got {inv_status}"
        assert commits_failed > 0, f"Expected commits_failed > 0, got {commits_failed}"
        assert run_status in ("PARTIAL", "FAILED"), f"Expected PARTIAL or FAILED, got {run_status}"
        assert reason == "COMMITS_FAILED", f"Expected reason COMMITS_FAILED, got {reason}"

        conn.close()

    finally:
        inv_module.analyze_content = original


@pytest.mark.v4_mandatory
def test_max_commits_status_reason(tmp_path):
    """Test that max-commits limit results in PARTIAL status with reason MAX_COMMITS."""
    # Create test repo
    repo_path = tmp_path / "repo"
    repo_path.mkdir()

    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )

    # Create many commits
    for i in range(10):
        (repo_path / f"file{i}.txt").write_text(f"Content {i}\n")
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "-m", f"Commit {i}"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

    # Run investigation with low max_commits
    db_path = tmp_path / "test.db"
    investigate_history(repo_path, db_path, max_commits=3, max_seconds=300)

    # Check status and reason
    conn = connect(str(db_path))
    cursor = conn.execute(
        "SELECT i.status, i.limit_hit, r.status, r.reason "
        "FROM investigations i "
        "JOIN run_repositories r ON i.run_id = r.run_id "
        "WHERE i.investigation_id = 1"
    )
    inv_status, limit_hit, run_status, reason = cursor.fetchone()

    assert inv_status == "PARTIAL", f"Expected PARTIAL, got {inv_status}"
    assert limit_hit == "MAX_COMMITS", f"Expected limit_hit MAX_COMMITS, got {limit_hit}"
    assert run_status == "PARTIAL", f"Expected run status PARTIAL, got {run_status}"
    assert reason == "MAX_COMMITS", f"Expected reason MAX_COMMITS, got {reason}"

    conn.close()
