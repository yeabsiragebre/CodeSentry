"""Offline integration tests for the production-path replay tool."""

from scripts.replay_commit_search import run_replay


def test_replay_exercises_search_detail_storage_and_rate_limit_retry(monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-replay-key-material-long-enough")

    result = run_replay(workers=4, commits_per_keyword=11, rate_limit_once=True)

    assert result["status"] == "COMPLETED"
    assert result["stop_reason"] is None
    assert result["commits_inspected"] == 22
    assert result["findings"] == 22
    assert result["requests"] == 27  # 22 details + 4 pages + one 429 retry
    assert result["request_counts"] == {"search": 5, "detail": 22, "other": 0}
    assert result["rate_limit_events"] == 1
    assert result["http_statuses"] == {"200": 26, "429": 1}
    assert result["coverage"]["coverage_state"] == "COMPLETE_WITHIN_CONFIGURED_BOUNDS"
    assert result["elapsed_virtual_seconds"] >= 1


def test_replay_without_rate_limit_completes_all_requested_results(monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-replay-key-material-long-enough")

    result = run_replay(
        workers=2,
        commits_per_keyword=3,
        rate_limit_once=False,
        keywords=("synthetic key",),
    )

    assert result["status"] == "COMPLETED"
    assert result["commits_inspected"] == 3
    assert result["findings"] == 3
    assert result["rate_limit_events"] == 0
    assert result["request_counts"] == {"search": 1, "detail": 3, "other": 0}
