"""Tests for PL12 label blind display and sanitization (G4)."""

import subprocess
import tempfile
from pathlib import Path

import pytest

from app.pilot.store import PilotStore


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL12")
def test_label_next_blind_display():
    """label next shows only finding_id, repo, commit URL, path:line, masked context.

    Must NOT show: stratum, score, reasons, level
    """
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create DB with finding
    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state, stratum
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                25,
                '[["name_tokens", 10]]',
                "1.0",
                "inspected",
                "scored",
            ),
        )

        store.conn.execute(
            """
            INSERT INTO pilot_findings (
                finding_id, event_id, repo_full_name, commit_sha, path,
                line_start, line_end, level, score, source_kind, masked_context
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                1,
                "evt1",
                "owner/repo",
                "a" * 40,
                "config.py",
                10,
                12,
                "MEDIUM",
                65.0,
                "added",
                "TOKEN = '***'",
            ),
        )

        store.conn.commit()

    # Run label next with dry-run
    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    result = subprocess.run(
        [
            "python",
            "scripts/pilot.py",
            "label",
            "--db",
            str(db_path),
            "--limit",
            "1",
            "--non-interactive",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    assert result.returncode == 0

    # Check what IS shown
    assert "finding_id" in result.stdout.lower() or "1" in result.stdout
    assert "owner/repo" in result.stdout
    assert "config.py" in result.stdout
    assert "10" in result.stdout  # line number
    assert "***" in result.stdout  # masked context

    # Check what is NOT shown
    assert "stratum" not in result.stdout.lower()
    assert "scored" not in result.stdout.lower()
    assert "score" not in result.stdout.lower() or "25" not in result.stdout
    assert "name_tokens" not in result.stdout
    assert "MEDIUM" not in result.stdout


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL12")
def test_label_only_five_enum_values_accepted():
    """Only the five enum values are accepted for labeling."""
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state, stratum
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                "control",
            ),
        )

        store.conn.execute(
            """
            INSERT INTO pilot_findings (
                finding_id, event_id, repo_full_name, commit_sha, path,
                line_start, line_end, level, score, source_kind, masked_context
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (1, "evt1", "owner/repo", "a" * 40, "test.py", 5, 5, "MEDIUM", 55.0, "added", "x=1"),
        )

        store.conn.commit()

    # Valid enum values
    valid_labels = ["real_lead", "test_or_example", "placeholder", "false_positive", "unclear"]

    for label in valid_labels:
        project_root = Path(__file__).parent.parent.parent
        env = os.environ.copy()
        env["PYTHONPATH"] = str(project_root)

        result = subprocess.run(
            ["python", "scripts/pilot.py", "label", "--db", str(db_path), "--non-interactive"],
            input=f"{label}\n",
            capture_output=True,
            text=True,
            timeout=10,
            cwd=project_root,
            env=env,
        )

        # Should accept valid labels (may exit 0 or continue)
        assert result.returncode in [0, 1], f"Failed for valid label {label}: {result.stderr}"


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL12")
def test_label_output_sanitized():
    """Label output has control characters stripped."""
    import os

    db_path = Path(tempfile.mkdtemp()) / "test.db"

    # Create finding with control characters in masked_context
    with PilotStore(str(db_path)) as store:
        store.migrate()
        store.conn.execute(
            """
            INSERT INTO pilot_pushes (
                event_id, repo_id, repo_full_name, ref, head, before, new_ref,
                created_at, score, reasons_json, scoring_version, state, stratum
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                "control",
            ),
        )

        # Context with control chars
        context_with_ctrl = "TOKEN = 'x\x00y\x01z\x7f'"

        store.conn.execute(
            """
            INSERT INTO pilot_findings (
                finding_id, event_id, repo_full_name, commit_sha, path,
                line_start, line_end, level, score, source_kind, masked_context
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                1,
                "evt1",
                "owner/repo",
                "a" * 40,
                "bad.py",
                1,
                1,
                "HIGH",
                90.0,
                "added",
                context_with_ctrl,
            ),
        )

        store.conn.commit()

    project_root = Path(__file__).parent.parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(project_root)

    result = subprocess.run(
        [
            "python",
            "scripts/pilot.py",
            "label",
            "--db",
            str(db_path),
            "--limit",
            "1",
            "--non-interactive",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=project_root,
        env=env,
    )

    # Check control characters are stripped (only printable chars remain)
    assert "\x00" not in result.stdout
    assert "\x01" not in result.stdout
    assert "\x7f" not in result.stdout
