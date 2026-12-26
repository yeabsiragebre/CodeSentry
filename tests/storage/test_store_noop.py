"""Tests for no-op run status (up-to-date repositories)."""

import sqlite3

import pytest

from app.storage.db import migrate
from app.storage.store import RepoInfo, Store
from app.storage.versions import compute_detector_hash


@pytest.fixture
def db_path(tmp_path):
    """Create a temporary database."""
    path = tmp_path / "test.db"
    conn = sqlite3.connect(str(path))
    migrate(conn)
    conn.close()
    return path


@pytest.fixture
def store(db_path):
    """Create a Store instance."""
    from datetime import UTC, datetime

    conn = sqlite3.connect(str(db_path))
    conn.isolation_level = None  # Autocommit mode for testing
    return Store(conn, lambda: datetime.now(UTC))


def test_up_to_date_second_scan(store):
    """A second scan of an unchanged repo ends COMPLETED/UP_TO_DATE."""
    detector_hash = compute_detector_hash()
    repo_id = "test-repo"

    # First scan: process one commit
    store.upsert_repository(
        RepoInfo(repo_id=repo_id, full_name=repo_id, source_type="local", html_url=None)
    )

    run_id_1 = store.start_run("local", detector_hash, None)
    commit_sha = "a" * 40

    store.commit_unit(run_id_1, repo_id, commit_sha, [], "COMPLETED", 0)
    store.record_repo_result(
        run_id=run_id_1,
        repo_id=repo_id,
        status="COMPLETED",
        commits_planned=1,
        commits_inspected=1,
        commits_skipped_known=0,
        reason=None,
    )
    store.finish_run(run_id_1, "COMPLETED")

    # Second scan: 0 planned commits (already up to date)
    run_id_2 = store.start_run("local", detector_hash, None)
    store.record_repo_result(
        run_id=run_id_2,
        repo_id=repo_id,
        status="COMPLETED",
        commits_planned=0,
        commits_inspected=0,
        commits_skipped_known=1,
        reason="UP_TO_DATE",
    )
    store.finish_run(run_id_2, "COMPLETED")

    # Verify second run
    conn = store.conn
    cursor = conn.execute("SELECT status FROM scan_runs WHERE run_id = ?", (run_id_2,))
    run_status = cursor.fetchone()[0]

    cursor = conn.execute(
        "SELECT status, reason FROM run_repositories WHERE run_id = ? AND repo_id = ?",
        (run_id_2, repo_id),
    )
    row = cursor.fetchone()
    repo_status, reason = row[0], row[1]

    assert run_status == "COMPLETED", "Run status should be COMPLETED"
    assert repo_status == "COMPLETED", "Repo status should be COMPLETED"
    assert reason == "UP_TO_DATE", "Reason should be UP_TO_DATE"


def test_failed_commit_stays_partial(store):
    """A scan with a failed commit stays PARTIAL."""
    detector_hash = compute_detector_hash()
    repo_id = "test-repo"

    store.upsert_repository(
        RepoInfo(repo_id=repo_id, full_name=repo_id, source_type="local", html_url=None)
    )

    run_id = store.start_run("local", detector_hash, None)

    # Process two commits: one succeeds, one fails
    commit_1 = "a" * 40
    commit_2 = "b" * 40

    store.commit_unit(run_id, repo_id, commit_1, [], "COMPLETED", 0)
    store.commit_unit(run_id, repo_id, commit_2, [], "FAILED", 0)

    store.record_repo_result(
        run_id=run_id,
        repo_id=repo_id,
        status="PARTIAL",
        commits_planned=2,
        commits_inspected=2,
        commits_skipped_known=0,
        reason=None,
    )
    store.finish_run(run_id, "PARTIAL")

    # Verify
    conn = store.conn
    cursor = conn.execute("SELECT status FROM scan_runs WHERE run_id = ?", (run_id,))
    run_status = cursor.fetchone()[0]

    cursor = conn.execute(
        "SELECT status FROM run_repositories WHERE run_id = ? AND repo_id = ?", (run_id, repo_id)
    )
    repo_status = cursor.fetchone()[0]

    assert run_status == "PARTIAL"
    assert repo_status == "PARTIAL"
