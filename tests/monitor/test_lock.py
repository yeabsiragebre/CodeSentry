"""Tests for app/monitor/lock.py - file-based locking."""

import os
from datetime import UTC, datetime, timedelta

import pytest

from app.monitor.lock import FileLock, LockError

pytestmark = pytest.mark.v5_mandatory


@pytest.mark.v5_req("M16")
def test_second_acquisition_refused(tmp_path):
    """Second acquisition is refused when lock is held."""
    lock_file = tmp_path / "test.lock"
    lock1 = FileLock(str(lock_file))
    lock1.acquire()

    lock2 = FileLock(str(lock_file))
    with pytest.raises(LockError, match="Another scan is active"):
        lock2.acquire()

    lock1.release()


@pytest.mark.v5_req("M16")
def test_stale_lock_replaced_with_warning(tmp_path, capsys):
    """Stale lock (injected age) is replaced with a warning."""
    lock_file = tmp_path / "test.lock"

    # Create a stale lock by writing an old timestamp
    old_time = datetime.now(UTC) - timedelta(hours=7)
    lock_content = f"{old_time.isoformat()}\n12345\n"
    lock_file.write_text(lock_content)

    # New lock should replace the stale one
    lock = FileLock(str(lock_file), stale_hours=6)
    lock.acquire()

    captured = capsys.readouterr()
    assert "WARNING: Replacing stale lock" in captured.out
    assert "age 7." in captured.out
    assert "PID 12345" in captured.out

    lock.release()


@pytest.mark.v5_req("M16")
def test_lock_removed_in_finally(tmp_path):
    """Lock is removed in finally block even on exception."""
    lock_file = tmp_path / "test.lock"

    try:
        with FileLock(str(lock_file)):
            assert lock_file.exists()
            raise ValueError("test exception")
    except ValueError:
        pass

    # Lock should be cleaned up
    assert not lock_file.exists()


@pytest.mark.v5_req("M16")
def test_lock_content_is_time_and_pid_only(tmp_path):
    """Lock content contains only time and PID."""
    lock_file = tmp_path / "test.lock"
    lock = FileLock(str(lock_file))
    lock.acquire()

    content = lock_file.read_text()
    lines = content.strip().split("\n")

    assert len(lines) == 2
    # First line is ISO timestamp
    timestamp = datetime.fromisoformat(lines[0].replace("Z", "+00:00"))
    assert timestamp.tzinfo is not None
    # Second line is PID
    pid = int(lines[1])
    assert pid == os.getpid()

    lock.release()
