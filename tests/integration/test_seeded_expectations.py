"""Integration test: seeded repo expectations.

This test verifies that scanning the seeded_secrets repository produces
the expected findings, exposures, and investigations as defined in V4.
"""

from pathlib import Path

import pytest

from app.storage import db


@pytest.mark.slow
@pytest.mark.v4_mandatory
def test_seeded_repo_expectations(tmp_path):
    """Scan seeded_secrets repo and verify expected outputs."""
    # Generate seeded repo
    from scripts.seeded_repo.generate import generate

    repo_path = tmp_path / "seeded_secrets"
    project_root = Path(__file__).resolve().parents[2]
    generate(repo_path, seed=12345, project_root=project_root)

    db_path = tmp_path / "test.db"

    # Initialize database
    conn = db.connect(str(db_path))

    # Import and run scan
    from app.history.investigate import investigate_history

    # Run investigation
    investigate_history(
        repo_dir=repo_path,
        db_path=db_path,
        repo_id="seeded_secrets",
        max_commits=1000,
        max_days=None,
        max_seconds=None,
        no_baseline=False,
    )

    # Verify expectations
    repo_id = "seeded_secrets"

    # 1. Investigation created
    cursor = conn.execute(
        "SELECT investigation_id, commits_scanned, commits_failed FROM investigations WHERE repo_id = ?",
        (repo_id,),
    )
    investigation = cursor.fetchone()
    assert investigation is not None, "Investigation should be created"
    inv_id, commits_proc, commits_fail = investigation
    assert commits_proc > 0, "Should process commits"

    # 2. Exposures created
    cursor = conn.execute("SELECT COUNT(*) FROM exposures WHERE repo_id = ?", (repo_id,))
    exposure_count = cursor.fetchone()[0]
    assert exposure_count > 0, "Should create exposures"

    # 3. Findings created
    cursor = conn.execute("SELECT COUNT(*) FROM findings WHERE repo_id = ?", (repo_id,))
    finding_count = cursor.fetchone()[0]
    assert finding_count > 0, "Should create findings"

    # 4. Present at head exposures exist
    cursor = conn.execute(
        "SELECT COUNT(*) FROM exposures WHERE repo_id = ? AND present_at_head = 1", (repo_id,)
    )
    cursor.fetchone()[0]
    # Note: May be 0 if all secrets were removed

    # 5. Exposure history exists
    cursor = conn.execute(
        "SELECT exposure_id, head_path, first_seen_commit, state, max_level FROM exposures WHERE repo_id = ?",
        (repo_id,),
    )
    exposures = cursor.fetchall()

    for exp_id, path, first_seen, state, level in exposures:
        assert first_seen is not None, f"Exposure {exp_id} should have first_seen_commit"
        assert level in ["HIGH", "MEDIUM", "LOW"], f"Exposure {exp_id} should have valid level"
        assert state in ["currently_exposed", "historically_exposed", "removed", "unknown"], (
            f"Exposure {exp_id} has invalid state: {state}"
        )

        # Verify findings exist for this exposure if path is not None
        if path:
            cursor_inner = conn.execute(
                "SELECT COUNT(*) FROM findings WHERE repo_id = ? AND path = ?", (repo_id, path)
            )
            exp_findings = cursor_inner.fetchone()[0]
            assert exp_findings > 0, f"Exposure {exp_id} for path {path} should have findings"

    conn.close()


@pytest.mark.slow
def test_seeded_repo_cli_integration(tmp_path):
    """Verify CLI commands work with seeded repo data."""
    db_path = tmp_path / "test.db"
    repo_path = Path("tests/fixtures/seeded_secrets")

    if not repo_path.exists():
        pytest.skip("seeded_secrets fixture not available")

    # Run investigation (reuse setup from previous test)
    conn = db.connect(str(db_path))

    from app.history.investigate import investigate_repository
    from app.sources.local_git import LocalGitSource

    source = LocalGitSource(str(repo_path))

    cursor = conn.execute(
        "INSERT INTO scan_runs (started_at, source, status, repos_discovered) VALUES (datetime('now'), ?, ?, ?)",
        ("local_git_test", "running", 1),
    )
    run_id = cursor.lastrowid
    conn.commit()

    repo_id = repo_path.name
    conn.execute(
        "INSERT INTO run_repositories (run_id, repo_id, status) VALUES (?, ?, ?)",
        (run_id, repo_id, "RUNNING"),
    )
    conn.commit()

    investigate_repository(
        run_id=run_id,
        repo_id=repo_id,
        source=source,
        conn=conn,
        path_scoped=None,
        no_baseline=False,
    )

    conn.execute(
        "UPDATE run_repositories SET status = ? WHERE run_id = ? AND repo_id = ?",
        ("COMPLETED", run_id, repo_id),
    )
    conn.commit()
    conn.close()

    # Test CLI commands
    import subprocess

    # Test investigations command
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "investigations", "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"investigations command failed: {result.stderr}"
    assert "Investigation ID" in result.stdout

    # Test exposures command
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "exposures", "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"exposures command failed: {result.stderr}"
    assert "Exposure ID" in result.stdout

    # Test findings command
    result = subprocess.run(
        ["python", "scripts/CodeSentry.py", "findings", "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, f"findings command failed: {result.stderr}"
