from pathlib import Path

import main
from app.monitor import commit_search_lock
from app.storage import db


def test_post_scan_runs_when_scan_errors_after_persisting_run_id(monkeypatch):
    post_scan_runs: list[int] = []
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "security@example.org")

    def fail_after_persisted_run(_arguments):
        print("Run ID: 47")
        print("Scan failed after run creation.")
        return 1

    monkeypatch.setattr(main, "_invoke_scanner", fail_after_persisted_run)
    monkeypatch.setattr(main, "_post_scan", lambda run_id: post_scan_runs.append(run_id) or False)

    status, run_id = main._run_scan([])

    assert (status, run_id) == (1, 47)
    assert post_scan_runs == [47]


def test_scan_preflight_rejects_missing_disclosure_contact(monkeypatch):
    scanner_calls: list[bool] = []
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_AUTO_SEND_ENABLED", "true")
    monkeypatch.setenv("CODESENTRY_DISCLOSURE_CONTACT_EMAIL", "")
    monkeypatch.setattr(
        main,
        "_invoke_scanner",
        lambda _arguments: scanner_calls.append(True) or 0,
    )

    status, run_id = main._run_scan([])

    assert (status, run_id) == (2, None)
    assert scanner_calls == []


def test_completion_scheduler_waits_and_restarts_after_failed_persisted_run(monkeypatch, tmp_path):
    class FakeLock:
        def __init__(self, *_args, **_kwargs):
            pass

        def acquire(self):
            return None

        def release(self):
            return None

    class FakeEvent:
        def __init__(self):
            self.waits: list[float] = []

        def is_set(self):
            return False

        def wait(self, seconds):
            self.waits.append(seconds)
            return False

        def set(self):
            return None

    fake_event = FakeEvent()
    run_results = iter(((1, 47), (0, 48)))
    calls: list[tuple[int | None, int]] = []

    monkeypatch.setattr(
        main,
        "_schedule_settings",
        lambda: {
            "delay_seconds": 1800,
            "max_scan_seconds": 10800,
            "overlap_minutes": 15,
            "lookback_cap_hours": 4.0,
        },
    )
    monkeypatch.setattr(main.threading, "Event", lambda: fake_event)
    monkeypatch.setattr(commit_search_lock, "CommitSearchLock", FakeLock)
    monkeypatch.setattr(db, "database_lock_target", lambda _path: Path(tmp_path / "worker.db"))
    monkeypatch.setenv("CODESENTRY_DB_PATH", str(tmp_path / "worker.db"))

    def run_one_cycle(_arguments):
        status, run_id = next(run_results)
        calls.append((run_id, status))
        return status, run_id

    monkeypatch.setattr(main, "_run_scan", run_one_cycle)

    assert main._schedule(max_cycles=2) == 0
    assert calls == [(47, 1), (48, 0)]
    assert fake_event.waits == [1800]
