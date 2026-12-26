"""Tests for PL10 lag tracking and backfill-lag command."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.pilot.store import PilotStore


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL10")
def test_lag_seconds_recorded_during_inspection():
    """lag_seconds is calculated and stored during inspection."""
    from app.github.budget import RequestBudget
    from app.github.client import GitHubClient
    from app.pilot.inspector import inspect_push
    from tests.support.mock_github import MockGitHub

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    mock = MockGitHub(seed=1)
    mock.add_repository("owner/repo", repo_id="123")

    base_sha = mock.add_commit("owner/repo", "2026-11-03T10:00:00Z", [])
    head_sha = mock.add_commit("owner/repo", "2026-11-03T10:01:00Z", [])
    mock.set_compare("owner/repo", base_sha, head_sha, total_commits=1, files=[])

    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                head_sha,
                base_sha,
                0,
                "2026-11-03T10:00:00Z",
                10,
                "[]",
                "1.0",
                "selected",
            ),
        )
        store.conn.commit()

    # Inspection time is 2 hours after push
    clock = lambda: datetime(2026, 11, 3, 12, 0, 0, tzinfo=UTC)

    budget = RequestBudget(max_requests=10)
    client = GitHubClient(token="fake", budget=budget, transport=mock.transport)

    with PilotStore(str(db_path)) as store:
        inspect_push(
            "evt1",
            "owner/repo",
            base_sha,
            head_sha,
            False,
            "2026-11-03T10:00:00Z",
            client,
            store,
            clock,
            3,
        )

        # Check lag_seconds is recorded
        row = store.conn.execute(
            """
            SELECT lag_seconds FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] is not None
        # 2 hours = 7200 seconds
        assert row[0] == 7200


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL10")
def test_backfill_lag_command():
    """backfill-lag fills NULL lag_seconds from inspected_at - created_at."""
    import os
    import subprocess

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create DB with inspected push lacking lag_seconds
    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state,
                result_status, inspected_at, lag_seconds
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                "a" * 40,
                "b" * 40,
                0,
                "2026-11-03T10:00:00Z",
                10,
                "[]",
                "1.0",
                "inspected",
                "COMPLETE",
                "2026-11-03T12:00:00Z",
                None,
            ),
        )
        store.conn.commit()

    # Set PYTHONPATH
    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    # Run backfill-lag
    result = subprocess.run(
        ["python", "scripts/pilot.py", "backfill-lag", "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode == 0, f"Failed: {result.stderr}"

    # Check .bak was created
    bak_path = db_path.parent / (db_path.name + ".bak")
    assert bak_path.exists()

    # Check lag_seconds was filled
    with PilotStore(str(db_path)) as store:
        row = store.conn.execute(
            """
            SELECT lag_seconds FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] is not None
        # 2 hours = 7200 seconds
        assert row[0] == 7200


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL10")
def test_backfill_lag_idempotent():
    """backfill-lag is idempotent, doesn't change existing values."""
    import os
    import subprocess

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state,
                result_status, inspected_at, lag_seconds
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                "evt1",
                "123",
                "owner/repo",
                "refs/heads/main",
                "a" * 40,
                "b" * 40,
                0,
                "2026-11-03T10:00:00Z",
                10,
                "[]",
                "1.0",
                "inspected",
                "COMPLETE",
                "2026-11-03T12:00:00Z",
                5000,
            ),
        )  # Already set
        store.conn.commit()

    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    # Run backfill-lag twice
    subprocess.run(
        ["python", "scripts/pilot.py", "backfill-lag", "--db", str(db_path)],
        capture_output=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    # Remove .bak for second run
    bak_path = db_path.parent / (db_path.name + ".bak")
    bak_path.unlink()

    subprocess.run(
        ["python", "scripts/pilot.py", "backfill-lag", "--db", str(db_path)],
        capture_output=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    # Check value unchanged
    with PilotStore(str(db_path)) as store:
        row = store.conn.execute(
            """
            SELECT lag_seconds FROM pilot_pushes WHERE event_id = ?
        """,
            ("evt1",),
        ).fetchone()

        assert row[0] == 5000  # Original value preserved


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL10")
def test_backfill_lag_refuses_if_bak_exists():
    """backfill-lag refuses to run if .bak already exists."""
    import os
    import subprocess

    db_path = Path(tempfile.mkdtemp()) / "test.db"
    bak_path = db_path.parent / (db_path.name + ".bak")

    with PilotStore(str(db_path)) as store:
        store.migrate()

    # Create .bak file
    bak_path.write_text("existing backup")

    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    # Run backfill-lag
    result = subprocess.run(
        ["python", "scripts/pilot.py", "backfill-lag", "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode != 0
    assert "bak" in result.stderr.lower() or "backup" in result.stderr.lower()
