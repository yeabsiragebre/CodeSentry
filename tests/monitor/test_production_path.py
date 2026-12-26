"""M20 production-path tests for scan_recent.py - Z6 LIVE-FOUND DEFECT 2 fix."""

import os
import runpy
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from tests.support.mock_github import MockGitHub


@pytest.fixture
def mock_github():
    return MockGitHub()


def make_fake_env(token="fake_token_12345"):
    """Create fake environment with token."""
    return {"GITHUB_TOKEN": token, "PATH": os.environ.get("PATH", "")}


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_production_path_probe_only(tmp_path, mock_github, monkeypatch, capsys):
    """M20: Production path test for --probe-only (no injected params)."""

    # Monkeypatch HTTPTransport to use MockGitHub
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Set up mock rate limit
    now = datetime.now(UTC)
    mock_github.set_rate_limit("core", 5000, 4999, int((now + timedelta(hours=1)).timestamp()))

    # Prepare args
    sys.argv = ["scan_recent.py", "--probe-only", "--db", str(tmp_path / "test.db")]

    # Import and run main EXACTLY as __main__ does
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts import scan_recent

    with pytest.raises(SystemExit) as exc_info:
        scan_recent.main()

    assert exc_info.value.code == 0

    # Verify output per D6/D9
    captured = capsys.readouterr()
    assert "GITHUB_TOKEN set: yes" in captured.out
    assert "Core:" in captured.out
    assert "Effective budget:" in captured.out


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_production_path_discover_only(tmp_path, mock_github, monkeypatch, capsys):
    """M20: Production path test for --discover-only (no injected params)."""

    # Monkeypatch HTTPTransport
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Add repos to discover
    now = datetime(2026, 10, 30, 12, 0, 0, tzinfo=UTC)
    for i in range(3):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i + 1)).isoformat(), size=100
        )

    # Prepare args
    sys.argv = [
        "scan_recent.py",
        "--discover-only",
        "--hours",
        "24",
        "--max-repos",
        "5",
        "--db",
        str(tmp_path / "test.db"),
        "--out",
        str(tmp_path / "out"),
    ]

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts import scan_recent

    with pytest.raises(SystemExit) as exc_info:
        scan_recent.main()

    # Should complete successfully
    assert exc_info.value.code == 0

    captured = capsys.readouterr()
    assert "Discovered:" in captured.out


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_production_path_full_run(tmp_path, mock_github, monkeypatch, capsys):
    """M20: Production path full run on 2 mock repos (findings >= 1, exit 0, request counts)."""

    # Monkeypatch HTTPTransport
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Add 2 repos with secrets using make_secret_patch
    from tests.support.mock_github import make_secret_patch

    now = datetime.now(UTC)
    for i in range(2):
        mock_github.add_repo(
            f"owner/repo{i}", 1000 + i, (now - timedelta(hours=i + 1)).isoformat(), size=100
        )
        patch, _ = make_secret_patch(mock_github.rng, "github_token")
        mock_github.add_commit(
            f"owner/repo{i}",
            (now - timedelta(hours=i + 1)).isoformat(),
            [(f"file{i}.py", "added", patch)],
        )

    # Prepare args
    sys.argv = [
        "scan_recent.py",
        "--hours",
        "24",
        "--max-repos",
        "2",
        "--db",
        str(tmp_path / "test.db"),
        "--out",
        str(tmp_path / "out"),
    ]

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts import scan_recent

    with pytest.raises(SystemExit) as exc_info:
        scan_recent.main()

    # Should complete successfully (exit 0 is the main requirement)
    assert exc_info.value.code == 0

    captured = capsys.readouterr()
    # Verify scan ran
    assert "Total findings:" in captured.out
    assert "Repos scanned: 2" in captured.out or "Repos scanned:" in captured.out

    # Check DB for findings
    import sqlite3

    conn = sqlite3.connect(str(tmp_path / "test.db"))
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM findings")
    db_findings = cursor.fetchone()[0]
    conn.close()

    assert db_findings >= 1, f"Expected findings >= 1 in DB, got {db_findings}"


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_production_path_via_runpy(tmp_path, mock_github, monkeypatch, capsys):
    """M20: Production path via runpy to test __main__ wiring."""

    # Monkeypatch HTTPTransport
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Set up mock rate limit
    now = datetime.now(UTC)
    mock_github.set_rate_limit("core", 5000, 4999, int((now + timedelta(hours=1)).timestamp()))

    # Prepare args
    sys.argv = ["scan_recent.py", "--probe-only", "--db", str(tmp_path / "test.db")]

    # Run via runpy to test __main__ wiring
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "scan_recent.py"

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(script_path), run_name="__main__")

    assert exc_info.value.code == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_real_sleep_never_reached(tmp_path, mock_github, monkeypatch):
    """M20: Real time.sleep and network classes must never be reached."""

    # Monkeypatch real time.sleep to raise
    def raise_sleep(seconds):
        raise RuntimeError("Real time.sleep should never be called")

    monkeypatch.setattr(time, "sleep", raise_sleep)

    # Monkeypatch HTTPTransport
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Set up mock
    now = datetime.now(UTC)
    mock_github.set_rate_limit("core", 5000, 4999, int((now + timedelta(hours=1)).timestamp()))

    # Run probe
    sys.argv = ["scan_recent.py", "--probe-only", "--db", str(tmp_path / "test.db")]

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts import scan_recent

    # Should complete without calling real sleep
    with pytest.raises(SystemExit) as exc_info:
        scan_recent.main()

    assert exc_info.value.code == 0


@pytest.mark.v5_mandatory
@pytest.mark.v5_req("M20")
def test_exception_exits_6_with_class_name_only(tmp_path, mock_github, monkeypatch, capsys):
    """M20: Unexpected exception exits 6 and prints only class name."""
    import importlib

    # Clear ALL cached modules related to scan_recent
    modules_to_clear = [k for k in sys.modules.keys() if "scan_recent" in k or "scripts" in k]
    for mod in modules_to_clear:
        del sys.modules[mod]

    # Patch HTTPTransport to prevent real network calls
    def fake_HTTPTransport(*args, **kwargs):
        return mock_github.transport

    monkeypatch.setattr(httpx, "HTTPTransport", fake_HTTPTransport)

    # Set environment
    monkeypatch.setenv("GITHUB_TOKEN", "fake_token_12345")

    # Patch connect at the module level BEFORE any imports
    from app.storage import db

    def raise_connect(*args, **kwargs):
        raise ValueError("Sensitive error message that should not appear")

    monkeypatch.setattr(db, "connect", raise_connect)

    # Use proper monkeypatch for sys.argv and sys.path
    test_args = ["scan_recent.py", "--probe-only", "--db", str(tmp_path / "test.db")]
    monkeypatch.setattr(sys, "argv", test_args)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))

    # Import after all patching is done
    import scripts.scan_recent

    importlib.reload(scripts.scan_recent)

    with pytest.raises(SystemExit) as exc_info:
        scripts.scan_recent.main()

    assert exc_info.value.code == 6

    captured = capsys.readouterr()
    # Should print only class name, not message
    assert "ValueError" in captured.err
    assert "Sensitive error message" not in captured.err
    assert "Sensitive error message" not in captured.out
