"""Tests for PL04 select dry-run and source filtering (G3)."""

import subprocess
import tempfile
from pathlib import Path

import pytest

from app.pilot.store import PilotStore


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_select_dry_run_writes_nothing():
    """--dry-run prints stats but writes nothing to DB."""
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create DB with candidates
    with PilotStore(str(db_path)) as store:
        store.migrate()
        for i in range(50):
            store.conn.execute(
                """
                INSERT INTO pilot_pushes (
                    event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                    created_at, score, reasons_json, scoring_version, state, source_file
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    f"evt{i}",
                    f"repo{i}",
                    "owner/repo",
                    "refs/heads/main",
                    "a" * 40,
                    "b" * 40,
                    0,
                    "2026-11-03T10:00:00Z",
                    10 + i,
                    "[]",
                    "1.0",
                    "candidate",
                    "2026-11-06-7.json.gz",
                ),
            )
        store.conn.commit()

    # Get file size and row counts before
    size_before = db_path.stat().st_size
    with PilotStore(str(db_path)) as store:
        selected_before = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE state='selected'"
        ).fetchone()[0]

    # Run with dry-run
    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    result = subprocess.run(
        [
            "python",
            "scripts/pilot.py",
            "select",
            "--db",
            str(db_path),
            "--push-budget",
            "20",
            "--control-fraction",
            "0.5",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode == 0
    assert "control" in result.stdout.lower()
    assert "scored" in result.stdout.lower()

    # Check nothing written
    size_after = db_path.stat().st_size
    with PilotStore(str(db_path)) as store:
        selected_after = store.conn.execute(
            "SELECT COUNT(*) FROM pilot_pushes WHERE state='selected'"
        ).fetchone()[0]

    assert size_after == size_before, "File size changed"
    assert selected_after == selected_before, "Row counts changed"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_select_only_source_filters_candidates():
    """--only-source restricts candidates to that source file."""
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create DB with candidates from different sources
    with PilotStore(str(db_path)) as store:
        store.migrate()
        for i in range(20):
            source = "2026-11-06-7.json.gz" if i < 10 else "2026-11-06-8.json.gz"
            store.conn.execute(
                """
                INSERT INTO pilot_pushes (
                    event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                    created_at, score, reasons_json, scoring_version, state, source_file
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    f"evt{i}",
                    f"repo{i}",
                    "owner/repo",
                    "refs/heads/main",
                    "a" * 40,
                    "b" * 40,
                    0,
                    "2026-11-03T10:00:00Z",
                    10,
                    "[]",
                    "1.0",
                    "candidate",
                    source,
                ),
            )
        store.conn.commit()

    # Run with --only-source
    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    result = subprocess.run(
        [
            "python",
            "scripts/pilot.py",
            "select",
            "--db",
            str(db_path),
            "--push-budget",
            "5",
            "--only-source",
            "2026-11-06-7.json.gz",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode == 0

    # Check only source_file=7.json.gz was selected
    with PilotStore(str(db_path)) as store:
        selected = store.conn.execute("""
            SELECT source_file, COUNT(*)
            FROM pilot_pushes
            WHERE state='selected'
            GROUP BY source_file
        """).fetchall()

        assert len(selected) == 1, "Should only have one source"
        assert selected[0][0] == "2026-11-06-7.json.gz"
        assert selected[0][1] == 5


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL04")
def test_select_warns_on_mixed_sources():
    """Without --only-source, warns if candidates span multiple source files."""
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create DB with candidates from different sources
    with PilotStore(str(db_path)) as store:
        store.migrate()
        for i in range(20):
            source = "2026-11-06-7.json.gz" if i < 10 else "2026-11-06-8.json.gz"
            store.conn.execute(
                """
                INSERT INTO pilot_pushes (
                    event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                    created_at, score, reasons_json, scoring_version, state, source_file
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    f"evt{i}",
                    f"repo{i}",
                    "owner/repo",
                    "refs/heads/main",
                    "a" * 40,
                    "b" * 40,
                    0,
                    "2026-11-03T10:00:00Z",
                    10,
                    "[]",
                    "1.0",
                    "candidate",
                    source,
                ),
            )
        store.conn.commit()

    # Run without --only-source
    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    result = subprocess.run(
        ["python", "scripts/pilot.py", "select", "--db", str(db_path), "--push-budget", "10"],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode == 0
    assert "WARNING" in result.stdout or "warning" in result.stdout.lower()
    assert "2026-11-06-7.json.gz" in result.stdout
    assert "2026-11-06-8.json.gz" in result.stdout
