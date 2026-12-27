"""Test PL14: Production-path end-to-end test.

PL14: the real CLI dispatch runs ingest -> select -> mocked run -> report on a
fixture without live GitHub access; invalid numeric options fail before token
or network requirements are checked. A separate test covers direct execution.
"""

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
PILOT_SCRIPT = PROJECT_ROOT / "scripts" / "pilot.py"


def _build_archive_fixture(path: Path, count: int = 20) -> Path:
    """Build an offline GH Archive fixture so tests need no private data files."""
    from tests.support.gharchive_fixture import PushEventFixture, build_archive_fixture

    events = [
        PushEventFixture(
            event_id=f"synthetic-event-{index}",
            repo_id=str(1000 + index),
            repo_full_name=f"synthetic-owner/repo-{index}",
            actor_login="synthetic-contributor",
            ref="refs/heads/main",
            head=f"{index + 1:040x}",
            before=f"{index + count + 1:040x}",
            created_at="2026-11-06T07:00:00Z",
            push_id=str(2000 + index),
        )
        for index in range(count)
    ]
    build_archive_fixture(path, events)
    return path


def _prepare_cli(monkeypatch, mock_github=None):
    """Run the real CLI dispatch in-process with an offline HTTP transport."""
    import scripts.pilot as pilot

    if mock_github is not None:
        monkeypatch.setenv("GITHUB_TOKEN", "synthetic-test-token")
        monkeypatch.setattr(httpx, "HTTPTransport", lambda: mock_github.transport)
    return pilot


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL14")
def test_production_path_end_to_end(tmp_path, monkeypatch, capsys):
    """Production CLI dispatch: ingest -> select -> mocked run -> report."""
    from tests.support.mock_github import MockGitHub

    mock_github = MockGitHub()
    pilot = _prepare_cli(monkeypatch, mock_github)
    db_path = tmp_path / "pilot.db"
    archive_path = _build_archive_fixture(tmp_path / "synthetic-pushes.json.gz")

    # Step 1: Ingest
    assert pilot.main(["ingest", "--file", str(archive_path), "--db", str(db_path)]) == 0
    capsys.readouterr()

    # Step 2: Select
    assert (
        pilot.main(
            [
                "select",
                "--db",
                str(db_path),
                "--push-budget",
                "20",
                "--control-fraction",
                "0.5",
                "--seed",
                "42",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        pilot.main(
            ["run", "--db", str(db_path), "--max-requests", "20", "--per-push-requests", "3"]
        )
        == 0
    )
    assert mock_github.count > 0
    capsys.readouterr()

    # Step 4: Report
    assert pilot.main(["report", "--db", str(db_path), "--format", "json"]) == 0

    # Verify report output is valid JSON
    report_data = json.loads(capsys.readouterr().out)

    # Verify report structure (actual format from pilot.py)
    assert "selection" in report_data
    assert "total_selected" in report_data["selection"]
    assert report_data["selection"]["total_selected"] == 20


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL14")
def test_numeric_validation_before_network(tmp_path, monkeypatch, capsys):
    """Numeric options validated before any network calls."""
    pilot = _prepare_cli(monkeypatch)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    db_path = tmp_path / "pilot.db"

    # Try run with invalid max-requests (negative)
    assert pilot.main(["run", "--db", str(db_path), "--max-requests", "-10"]) == 2
    assert "max_requests" in capsys.readouterr().err.lower()

    # Try run with invalid per-push (zero)
    assert (
        pilot.main(
            ["run", "--db", str(db_path), "--max-requests", "100", "--per-push-requests", "0"]
        )
        == 2
    )
    assert "per_push_requests" in capsys.readouterr().err.lower()


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL14")
def test_run_exit_codes(tmp_path, monkeypatch, capsys):
    """Run command returns correct exit codes for different scenarios."""
    from tests.support.mock_github import MockGitHub

    pilot = _prepare_cli(monkeypatch, MockGitHub())
    db_path = tmp_path / "pilot.db"
    archive_path = _build_archive_fixture(tmp_path / "synthetic-pushes.json.gz")

    # Ingest and select
    assert pilot.main(["ingest", "--file", str(archive_path), "--db", str(db_path)]) == 0
    capsys.readouterr()
    assert (
        pilot.main(
            [
                "select",
                "--db",
                str(db_path),
                "--push-budget",
                "10",
                "--control-fraction",
                "0.5",
                "--seed",
                "42",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Run with sufficient budget (exit 0)
    assert (
        pilot.main(
            ["run", "--db", str(db_path), "--max-requests", "20", "--per-push-requests", "3"]
        )
        == 0
    )
    capsys.readouterr()

    # Run again (should be idempotent - already inspected)
    assert (
        pilot.main(
            ["run", "--db", str(db_path), "--max-requests", "100", "--per-push-requests", "3"]
        )
        == 0
    )


@pytest.mark.v52_mandatory
@pytest.mark.v52_req("PL14")
def test_main_invoked_as_module(tmp_path):
    """scripts/pilot.py can be invoked as __main__."""
    db_path = tmp_path / "test.db"
    archive_path = _build_archive_fixture(tmp_path / "synthetic-pushes.json.gz", count=1)

    # Run as module: python -m (would need module structure)
    # Instead verify direct invocation works
    result = subprocess.run(
        [sys.executable, str(PILOT_SCRIPT), "--help"], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0
    assert "pilot" in result.stdout.lower() or "usage" in result.stdout.lower()

    # Verify __name__ == "__main__" path works
    result = subprocess.run(
        [
            sys.executable,
            str(PILOT_SCRIPT),
            "ingest",
            "--file",
            str(archive_path),
            "--db",
            str(db_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, "Script should run when invoked directly"
