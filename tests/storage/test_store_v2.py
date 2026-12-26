"""Tests for V4 Store methods and schema v2 migration (Step 4)."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.storage.db import connect, current_version, migrate
from app.storage.store import ExposureRecord, Store
from app.storage.versions import DB_SCHEMA_VERSION


@pytest.fixture
def db_conn():
    """Create in-memory database with schema v2."""
    conn = connect(None)
    migrate(conn)
    return conn


@pytest.fixture
def store(db_conn):
    """Create Store instance."""
    return Store(db_conn, lambda: datetime.now(UTC))


def test_migration_v1_to_v2_creates_tables(tmp_path):
    """Test migration from v1 to v2 creates new tables."""
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_path))

    # Create v1 schema
    schema_v1_path = Path(__file__).parent.parent.parent / "app" / "storage" / "schema_v1.sql"
    schema_v1 = schema_v1_path.read_text(encoding="utf-8")

    conn.execute("BEGIN IMMEDIATE")
    for statement in schema_v1.split(";"):
        statement = statement.strip()
        if statement:
            conn.execute(statement)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("COMMIT")

    # Verify v1
    assert current_version(conn) == 1

    # Migrate to v2
    migrate(conn)

    # Verify current schema
    assert current_version(conn) == DB_SCHEMA_VERSION

    # Verify new tables exist
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in cursor.fetchall()]
    assert "investigations" in tables
    assert "exposures" in tables

    # Verify new columns exist
    cursor = conn.execute("PRAGMA table_info(findings)")
    columns = [row[1] for row in cursor.fetchall()]
    assert "exposure_id" in columns
    assert "origin" in columns

    conn.close()


def test_migration_v2_idempotent(db_conn):
    """Test migration at v2 is idempotent."""
    assert current_version(db_conn) == DB_SCHEMA_VERSION

    # Migrate again
    migrate(db_conn)

    # Still current
    assert current_version(db_conn) == DB_SCHEMA_VERSION


def test_migration_rejects_higher_version(tmp_path):
    """Test migration refuses to downgrade from higher version."""
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_path))

    # Set a version newer than the application supports
    conn.execute("PRAGMA user_version = 99")

    # Attempt migration
    with pytest.raises(ValueError, match="higher than supported"):
        migrate(conn)

    conn.close()


def test_migration_rollback_on_failure(tmp_path):
    """Test migration rolls back completely on error."""
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_path))

    # Create v1 schema
    schema_v1_path = Path(__file__).parent.parent.parent / "app" / "storage" / "schema_v1.sql"
    schema_v1 = schema_v1_path.read_text(encoding="utf-8")

    conn.execute("BEGIN IMMEDIATE")
    for statement in schema_v1.split(";"):
        statement = statement.strip()
        if statement:
            conn.execute(statement)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("COMMIT")

    # Inject failure by creating investigations table already
    conn.execute("CREATE TABLE investigations (id INTEGER)")

    # Attempt migration (should fail)
    with pytest.raises(Exception):
        migrate(conn)

    # Should still be v1
    assert current_version(conn) == 1

    # Original tables should still exist
    cursor = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='repositories'"
    )
    assert cursor.fetchone() is not None

    conn.close()


def test_save_exposures_supersedes_old_ones(store):
    """Test save_exposures marks old exposures as superseded."""
    from app.storage.store import RepoInfo

    # Setup
    repo_id = "test-repo"
    ref = "main"

    store.upsert_repository(RepoInfo(repo_id, repo_id, "local", None))
    run_id_1 = store.start_run("local", "hash1", None)
    inv_id_1 = store.start_investigation(
        run_id_1, repo_id, ref, "a" * 40, {}, "full", None, "hash1"
    )

    # Save first set of exposures
    exp1 = ExposureRecord(
        None,
        inv_id_1,
        repo_id,
        ref,
        "currently_exposed",
        "commit1",
        0,
        "commit2",
        1,
        "a" * 40,
        "file.py",
        10,
        2,
        "HIGH",
        0,
        datetime.now(UTC).isoformat(),
    )

    store.save_exposures(inv_id_1, repo_id, ref, [exp1], {exp1: []})

    # Finish first investigation
    store.finish_investigation(inv_id_1, "COMPLETED", {})
    store.finish_run(run_id_1, "COMPLETED")

    # Verify first exposure is not superseded
    cursor = store.conn.execute(
        "SELECT superseded FROM exposures WHERE investigation_id = ?", (inv_id_1,)
    )
    assert cursor.fetchone()[0] == 0

    # Save second set of exposures
    run_id_2 = store.start_run("local", "hash1", None)
    inv_id_2 = store.start_investigation(
        run_id_2, repo_id, ref, "b" * 40, {}, "full", None, "hash1"
    )

    exp2 = ExposureRecord(
        None,
        inv_id_2,
        repo_id,
        ref,
        "historically_exposed",
        "commit1",
        1,
        "commit3",
        0,
        "b" * 40,
        None,
        None,
        1,
        "MEDIUM",
        0,
        datetime.now(UTC).isoformat(),
    )

    store.save_exposures(inv_id_2, repo_id, ref, [exp2], {exp2: []})

    # Finish second investigation
    store.finish_investigation(inv_id_2, "COMPLETED", {})
    store.finish_run(run_id_2, "COMPLETED")

    # First exposure should now be superseded
    cursor = store.conn.execute(
        "SELECT superseded FROM exposures WHERE investigation_id = ?", (inv_id_1,)
    )
    assert cursor.fetchone()[0] == 1

    # Second exposure should not be superseded
    cursor = store.conn.execute(
        "SELECT superseded FROM exposures WHERE investigation_id = ?", (inv_id_2,)
    )
    assert cursor.fetchone()[0] == 0


def test_save_exposures_rollback_on_failure(store):
    """Test save_exposures rolls back completely on error."""
    from app.storage.store import RepoInfo

    # Setup
    repo_id = "test-repo"
    ref = "main"

    store.upsert_repository(RepoInfo(repo_id, repo_id, "local", None))
    run_id = store.start_run("local", "hash1", None)
    inv_id = store.start_investigation(run_id, repo_id, ref, "a" * 40, {}, "full", None, "hash1")

    # Create exposure with invalid state (should fail CHECK constraint)
    exp = ExposureRecord(
        None,
        inv_id,
        repo_id,
        ref,
        "INVALID_STATE",
        "commit1",
        0,
        "commit2",
        1,
        "a" * 40,
        "file.py",
        10,
        1,
        "HIGH",
        0,
        datetime.now(UTC).isoformat(),
    )

    # Should fail
    with pytest.raises(Exception):
        store.save_exposures(inv_id, repo_id, ref, [exp], {exp: []})

    # No exposures should have been saved
    cursor = store.conn.execute("SELECT COUNT(*) FROM exposures")
    assert cursor.fetchone()[0] == 0


def test_commit_unit_with_mark_complete_false(store):
    """Test commit_unit with mark_complete=False doesn't write commits_processed."""
    from app.storage.store import FindingRecord, RepoInfo

    # Setup
    repo_id = "test-repo"
    store.upsert_repository(RepoInfo(repo_id, repo_id, "local", None))
    run_id = store.start_run("local", "hash1", None)

    # Create finding
    finding = FindingRecord(
        repo_id, "a" * 40, "file.py", 10, 10, "HIGH", 0.9, "1.0", "hash1", '{"evidence": "test"}'
    )
    finding.origin = "baseline"

    # Store with mark_complete=False
    store.commit_unit(run_id, repo_id, "a" * 40, [finding], "COMPLETED", 0, mark_complete=False)

    # Finding should exist
    cursor = store.conn.execute("SELECT COUNT(*) FROM findings")
    assert cursor.fetchone()[0] == 1

    # commits_processed should NOT have an entry
    cursor = store.conn.execute(
        "SELECT COUNT(*) FROM commits_processed WHERE repo_id = ? AND commit_sha = ?",
        (repo_id, "a" * 40),
    )
    assert cursor.fetchone()[0] == 0


def test_finding_origin_stored(store):
    """Test findings.origin is stored correctly."""
    from app.storage.store import FindingRecord, RepoInfo

    # Setup
    repo_id = "test-repo"
    store.upsert_repository(RepoInfo(repo_id, repo_id, "local", None))
    run_id = store.start_run("local", "hash1", None)

    # Create diff finding
    finding_diff = FindingRecord(
        repo_id, "a" * 40, "file1.py", 10, 10, "HIGH", 0.9, "1.0", "hash1", '{"evidence": "test"}'
    )
    finding_diff.origin = "diff"

    # Create baseline finding
    finding_baseline = FindingRecord(
        repo_id, "b" * 40, "file2.py", 20, 20, "MEDIUM", 0.8, "1.0", "hash1", '{"evidence": "test"}'
    )
    finding_baseline.origin = "baseline"

    store.commit_unit(run_id, repo_id, "a" * 40, [finding_diff], "COMPLETED", 0)
    store.commit_unit(run_id, repo_id, "b" * 40, [finding_baseline], "COMPLETED", 0)

    # Verify origins
    cursor = store.conn.execute("SELECT origin FROM findings WHERE commit_sha = ?", ("a" * 40,))
    assert cursor.fetchone()[0] == "diff"

    cursor = store.conn.execute("SELECT origin FROM findings WHERE commit_sha = ?", ("b" * 40,))
    assert cursor.fetchone()[0] == "baseline"


def test_foreign_key_enforcement(store):
    """Test foreign keys are enforced for exposures."""
    # Try to insert exposure with invalid investigation_id
    with pytest.raises(Exception):
        store.conn.execute(
            "INSERT INTO exposures (investigation_id, repo_id, ref, state, "
            "present_at_head, head_sha, locations, max_level, superseded, created_at) "
            "VALUES (99999, 'repo', 'main', 'currently_exposed', 1, ?, 1, 'HIGH', 0, ?)",
            ("a" * 40, datetime.now(UTC).isoformat()),
        )


def test_check_constraints(store):
    """Test CHECK constraints on investigations and exposures."""
    from app.storage.store import RepoInfo

    # Setup
    repo_id = "test-repo"
    store.upsert_repository(RepoInfo(repo_id, repo_id, "local", None))
    run_id = store.start_run("local", "hash1", None)

    # Try invalid investigation status
    with pytest.raises(Exception):
        store.conn.execute(
            "INSERT INTO investigations (run_id, repo_id, ref, head_sha, status, "
            "started_at, scope, detector_hash) VALUES (?, ?, 'main', ?, 'INVALID', ?, 'full', 'hash1')",
            (run_id, repo_id, "a" * 40, datetime.now(UTC).isoformat()),
        )

    # Try invalid exposure state
    inv_id = store.start_investigation(run_id, repo_id, "main", "a" * 40, {}, "full", None, "hash1")

    with pytest.raises(Exception):
        store.conn.execute(
            "INSERT INTO exposures (investigation_id, repo_id, ref, state, "
            "present_at_head, head_sha, locations, max_level, superseded, created_at) "
            "VALUES (?, ?, 'main', 'INVALID', 1, ?, 1, 'HIGH', 0, ?)",
            (inv_id, repo_id, "a" * 40, datetime.now(UTC).isoformat()),
        )
