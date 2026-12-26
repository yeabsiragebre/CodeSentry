"""Tests for scripts/tr.py - the test runner with memory."""

import importlib.util
import sys
from pathlib import Path


def load_tr_module():
    """Load tr.py as a module."""
    tr_path = Path(__file__).resolve().parents[1] / "scripts" / "tr.py"
    spec = importlib.util.spec_from_file_location("tr", tr_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["tr"] = module
    spec.loader.exec_module(module)
    return module


tr = load_tr_module()


def test_digest_stable_and_crlf_insensitive(tmp_path):
    """Digest is stable and CRLF/LF-insensitive."""
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").mkdir()
    f1 = tmp_path / "app" / "test.py"
    f1.write_bytes(b"line1\nline2\n")
    d1 = tr.tree_digest(tmp_path)
    d2 = tr.tree_digest(tmp_path)
    assert d1 == d2
    f1.write_bytes(b"line1\r\nline2\r\n")
    d3 = tr.tree_digest(tmp_path)
    assert d1 == d3


def test_digest_changes_when_file_changes(tmp_path):
    """Digest changes when a file changes."""
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").mkdir()
    f1 = tmp_path / "app" / "test.py"
    f1.write_text("original")
    d1 = tr.tree_digest(tmp_path)
    f1.write_text("changed")
    d2 = tr.tree_digest(tmp_path)
    assert d1 != d2


def test_digest_ignores_pycache_and_pyc(tmp_path):
    """Digest ignores __pycache__ and .pyc files."""
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "app" / "test.py").write_text("code")
    d1 = tr.tree_digest(tmp_path)
    cache = tmp_path / "app" / "__pycache__"
    cache.mkdir()
    (cache / "test.cpython-311.pyc").write_bytes(b"compiled")
    (tmp_path / "app" / "other.pyc").write_bytes(b"pyc")
    d2 = tr.tree_digest(tmp_path)
    assert d1 == d2


def test_make_key_differs_per_command(tmp_path):
    """make_key produces different keys for different commands."""
    digest = "abc123"
    cmd1 = ["python", "-m", "pytest", "test_a.py"]
    cmd2 = ["python", "-m", "pytest", "test_b.py"]
    k1 = tr.make_key(digest, cmd1)
    k2 = tr.make_key(digest, cmd2)
    assert k1 != k2
    k3 = tr.make_key(digest, cmd1)
    assert k1 == k3


def test_execute_caches_second_identical_call(tmp_path):
    """execute() calls runner once for two identical calls (second is cached)."""
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "app" / "code.py").write_text("x = 1")
    cmd = ["python", "-c", "print('ok')"]
    digest = tr.tree_digest(tmp_path)
    key = tr.make_key(digest, cmd)
    calls = []

    def fake_runner(c, r):
        calls.append(c)
        return 0, "ok"

    e1, cached1 = tr.execute(cmd, root=tmp_path, runner=fake_runner, digest=digest, key=key)
    assert not cached1
    assert len(calls) == 1
    e2, cached2 = tr.execute(cmd, root=tmp_path, runner=fake_runner, digest=digest, key=key)
    assert cached2
    assert len(calls) == 1
    assert e1["key"] == e2["key"]


def test_execute_runs_again_after_file_change(tmp_path):
    """execute() runs again after a file change."""
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "data").mkdir()
    f = tmp_path / "app" / "code.py"
    f.write_text("x = 1")
    cmd = ["python", "-c", "print('ok')"]
    calls = []

    def fake_runner(c, r):
        calls.append(c)
        return 0, "ok"

    digest1 = tr.tree_digest(tmp_path)
    key1 = tr.make_key(digest1, cmd)
    e1, cached1 = tr.execute(cmd, root=tmp_path, runner=fake_runner, digest=digest1, key=key1)
    assert not cached1
    assert len(calls) == 1
    f.write_text("x = 2")
    digest2 = tr.tree_digest(tmp_path)
    key2 = tr.make_key(digest2, cmd)
    assert key1 != key2
    e2, cached2 = tr.execute(cmd, root=tmp_path, runner=fake_runner, digest=digest2, key=key2)
    assert not cached2
    assert len(calls) == 2


def test_summarize_parses_pytest_summary():
    """summarize() parses pytest summary lines."""
    text = "test file\ntest_a PASSED\ntest_b FAILED\n====== 2 passed, 1 failed in 1.23s ======"
    summary, failed = tr.summarize(text)
    assert "2 passed, 1 failed in 1.23s" in summary
    assert len(failed) == 0
    text2 = "FAILED test_x.py::test_foo - AssertionError: x != y\n====== 1 failed in 0.5s ======"
    summary2, failed2 = tr.summarize(text2)
    assert "1 failed in 0.5s" in summary2
    assert len(failed2) == 1
    assert "FAILED test_x.py::test_foo" in failed2[0]


def test_main_returns_2_for_non_python_command():
    """main() returns 2 for a non-python command without running anything."""
    result = tr.main(["--", "ruff", "check", "."])
    assert result == 2


def test_wait_returns_4_when_nothing_started(tmp_path):
    """wait() returns 4 when no job was started."""
    (tmp_path / "data" / "tr_logs").mkdir(parents=True)
    result = tr.wait("abcd1234", 5, root=tmp_path, sleep=lambda s: None)
    assert result == 4


def test_wait_returns_3_after_max_polls(tmp_path):
    """wait() returns 3 after more than MAX_POLLS polls."""
    (tmp_path / "data" / "tr_logs").mkdir(parents=True)
    lock = tmp_path / "data" / "tr_logs" / "abcd1234.lock"
    lock.write_text("99999 0")
    polls_file = tmp_path / "data" / "tr_logs" / "abcd1234.polls"
    polls_file.write_text(str(tr.MAX_POLLS))
    calls = []

    def fake_sleep(s):
        calls.append(s)
        if len(calls) > 1:
            lock.unlink()

    result = tr.wait("abcd1234", 90, root=tmp_path, sleep=fake_sleep)
    assert result == 3
