"""Tests for app/pilot/store.py"""

import sqlite3

import pytest

from app.pilot.store import PILOT_SCHEMA_VERSION, PilotStore


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_creates_schema_v1(tmp_path):
    """Fresh database migrates to schema v1."""
    db_path = tmp_path / "pilot.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        version = store.get_schema_version()

    assert version == 1
    assert db_path.exists()

    # Verify tables exist
    conn = sqlite3.connect(str(db_path))
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in cursor.fetchall()]
    conn.close()

    assert "pilot_runs" in tables
    assert "pilot_ingest_stats" in tables
    assert "pilot_pushes" in tables
    assert "pilot_findings" in tables
    assert "pilot_labels" in tables


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_migration_is_idempotent(tmp_path):
    """Running migration twice leaves database at v1."""
    db_path = tmp_path / "pilot.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        first_version = store.get_schema_version()

    with PilotStore(str(db_path)) as store:
        store.migrate()
        second_version = store.get_schema_version()

    assert first_version == 1
    assert second_version == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_rejects_newer_version(tmp_path):
    """Database with version > 1 is refused."""
    db_path = tmp_path / "pilot.db"

    # Create database and set version to 2
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA user_version = 2")
    conn.close()

    with pytest.raises(ValueError, match="newer than supported"):
        with PilotStore(str(db_path)) as store:
            store.migrate()


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_foreign_keys_enabled(tmp_path):
    """Foreign keys are enabled."""
    db_path = tmp_path / "pilot.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        cursor = store.conn.execute("PRAGMA foreign_keys")
        fk_enabled = cursor.fetchone()[0]

    assert fk_enabled == 1


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_check_constraints_work(tmp_path):
    """CHECK constraints reject bad values."""
    db_path = tmp_path / "pilot.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()

        # Try invalid kind
        with pytest.raises(sqlite3.IntegrityError):
            store.conn.execute("""
                INSERT INTO pilot_runs(kind, started_at, params_json)
                VALUES('invalid', '2026-11-03', '{}')
            """)

        # Try invalid head length
        with pytest.raises(sqlite3.IntegrityError):
            store.conn.execute("""
                INSERT INTO pilot_pushes(
                    event_id, repo_id, repo_full_name, ref, head, before,
                    new_ref, created_at, score, reasons_json, scoring_version
                )
                VALUES('e1', 'r1', 'user/repo', 'refs/heads/main',
                       'short', '0000000000000000000000000000000000000000',
                       0, '2026-11-03', 10, '[]', '1')
            """)


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_rollback_on_failure(tmp_path):
    """Migration failure rolls back and leaves version 0."""
    db_path = tmp_path / "pilot.db"

    # Create empty database
    conn = sqlite3.connect(str(db_path))
    conn.close()

    # Inject a failure by creating a conflicting table
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE pilot_runs(x INTEGER)")
    conn.close()

    try:
        with PilotStore(str(db_path)) as store:
            store.migrate()
    except Exception:
        pass  # Expected to fail

    # Version should still be 0
    conn = sqlite3.connect(str(db_path))
    cursor = conn.execute("PRAGMA user_version")
    version = cursor.fetchone()[0]
    conn.close()

    assert version == 0


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL11")
def test_pilot_store_constant_matches_actual_version(tmp_path):
    """PILOT_SCHEMA_VERSION constant equals the migrated version."""
    db_path = tmp_path / "pilot.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        version = store.get_schema_version()

    assert version == PILOT_SCHEMA_VERSION
    assert PILOT_SCHEMA_VERSION == 1
