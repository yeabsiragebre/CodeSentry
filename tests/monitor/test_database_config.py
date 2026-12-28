from __future__ import annotations

from scripts.scan_commits_v6 import main as scan_main


def _set_invalid_direct_database_url(monkeypatch) -> None:
    monkeypatch.setenv("CODESENTRY_DATABASE_URL", "postgresql://user:password@host/db")
    monkeypatch.setenv(
        "CODESENTRY_DATABASE_URL_UNPOOLED",
        "postgresql://user:password@host/db?channel_binding=not-valid",
    )


def test_scan_reports_invalid_database_url_without_traceback(monkeypatch, capsys) -> None:
    _set_invalid_direct_database_url(monkeypatch)
    monkeypatch.setenv("CODESENTRY_GITHUB_TOKENS", "synthetic-token")

    status = scan_main(["--hours", "1", "--max-pages-per-query", "1"])

    assert status == 2
    captured = capsys.readouterr()
    assert "Scan not started: invalid PostgreSQL connection setting" in captured.err
    assert "Traceback" not in captured.err
    assert "password" not in captured.err


def test_scheduler_reports_invalid_database_url_without_traceback(monkeypatch, capsys) -> None:
    _set_invalid_direct_database_url(monkeypatch)

    from main import _schedule

    status = _schedule(max_cycles=1)

    assert status == 2
    captured = capsys.readouterr()
    assert "Scheduler not started: invalid PostgreSQL connection setting" in captured.err
    assert "Traceback" not in captured.err
    assert "password" not in captured.err
