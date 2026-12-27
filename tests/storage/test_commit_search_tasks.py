from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest

from app.monitor.commit_search import SearchPage
from app.storage.db import connect, migrate
from app.storage.store import FindingRecord, RepoInfo, Store
from app.storage.versions import DB_SCHEMA_VERSION


@pytest.fixture
def task_store():
    conn = connect(None)
    migrate(conn)
    clock_time = datetime(2026, 12, 10, 12, tzinfo=UTC)
    store = Store(conn, clock=lambda: clock_time)
    run_id = store.start_run(
        source="github_search",
        detector_hash="a" * 64,
        window_start="2026-12-10T11:00:00Z",
        window_end="2026-12-10T12:00:00Z",
    )
    page = SearchPage(
        keyword="remove api key",
        window_start=clock_time - timedelta(hours=1),
        window_end=clock_time,
        page=1,
    )
    try:
        yield conn, store, run_id, page
    finally:
        conn.close()


def test_current_schema_adds_task_ledger():
    conn = connect(None)
    migrate(conn)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    columns = {row[1] for row in conn.execute("PRAGMA table_info(commit_search_tasks)")}
    assert version == DB_SCHEMA_VERSION
    assert {
        "run_id",
        "keyword_set_version",
        "keyword",
        "window_start",
        "window_end",
        "page",
        "status",
        "attempt_count",
        "incomplete_results",
        "result_window_truncated",
        "last_error_code",
    } <= columns
    task_commit_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(commit_search_task_commits)")
    }
    assert {"task_id", "repo_id", "commit_sha", "discovered_at"} <= task_commit_columns
    conn.close()


def test_health_view_contains_run_metadata_without_findings(task_store):
    _, store, run_id, _ = task_store
    health = store.get_commit_search_health()
    assert health["state"] == "RUNNING"
    assert health["latest_run"]["run_id"] == run_id
    assert health["task_counts"] == {}
    assert "findings" not in health["latest_run"]


def test_page_commit_provenance_is_bulk_inserted_idempotently(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    commits = [("101", "a" * 40), ("202", "b" * 40), ("", "c" * 40), ("303", "short")]

    store.record_commit_search_task_commits(task_id, commits)
    store.record_commit_search_task_commits(task_id, commits)

    rows = store.conn.execute(
        "SELECT repo_id, commit_sha FROM commit_search_task_commits "
        "WHERE task_id = ? ORDER BY repo_id",
        (task_id,),
    ).fetchall()
    assert rows == [("101", "a" * 40), ("202", "b" * 40)]


def test_health_view_handles_existing_empty_database_file():
    conn = connect(None)
    try:
        assert Store(conn, clock=lambda: datetime.now(UTC)).get_commit_search_health() == {
            "state": "NO_DATABASE",
            "latest_run": None,
            "task_counts": {},
        }
    finally:
        conn.close()


def test_new_run_overlap_check_is_serialized_across_connections(tmp_path):
    db_path = str(tmp_path / "run-lock.sqlite")
    setup = connect(db_path)
    migrate(setup)
    setup.close()
    barrier = Barrier(2)

    def start():
        conn = connect(db_path)
        try:
            store = Store(conn, clock=lambda: datetime(2026, 12, 10, 12, tzinfo=UTC))
            barrier.wait()
            try:
                return store.start_run("github_search", "a" * 64)
            except ValueError:
                return None
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: start(), range(2)))
    assert sum(run_id is not None for run_id in results) == 1


def test_task_creation_is_idempotent_and_lease_is_single_claim(task_store):
    _, store, run_id, page = task_store
    first_id = store.ensure_commit_search_task(run_id, page)
    assert store.ensure_commit_search_task(run_id, page) == first_id
    assert store.lease_commit_search_task(first_id) is True
    assert store.lease_commit_search_task(first_id) is False


def test_ensure_and_lease_is_atomic_and_does_not_claim_twice(task_store):
    _, store, run_id, page = task_store

    task_id = store.ensure_and_lease_commit_search_task(run_id, page)

    assert task_id > 0
    assert store.ensure_and_lease_commit_search_task(run_id, page) == 0
    row = store.list_commit_search_tasks(run_id)[0]
    assert row["status"] == "leased"
    assert row["attempt_count"] == 1

    tasks = store.list_commit_search_tasks(run_id)
    assert len(tasks) == 1
    assert tasks[0]["status"] == "leased"
    assert tasks[0]["attempt_count"] == 1
    assert "remove api key" in tasks[0]["query_text"]


def test_page_batch_is_claimed_once_as_a_group(task_store):
    _, store, run_id, first_page = task_store
    second_page = SearchPage(
        keyword="remove token",
        window_start=first_page.window_start,
        window_end=first_page.window_end,
        page=1,
    )

    claimed = store.ensure_and_lease_commit_search_tasks(run_id, (first_page, second_page))

    assert [page.keyword for page, _ in claimed] == ["remove api key", "remove token"]
    assert all(task_id > 0 for _, task_id in claimed)
    assert store.ensure_and_lease_commit_search_tasks(run_id, (first_page, second_page)) == []
    rows = store.list_commit_search_tasks(run_id)
    assert [row["attempt_count"] for row in rows] == [1, 1]
    assert all(row["status"] == "leased" for row in rows)


def test_page_result_stores_coverage_metadata_and_can_be_retried(task_store):
    conn, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    assert store.lease_commit_search_task(task_id)
    store.finish_commit_search_task(
        task_id,
        status="incomplete",
        total_count=1_250,
        response_count=100,
        incomplete_results=True,
        result_window_truncated=True,
    )
    row = store.list_commit_search_tasks(run_id)[0]
    assert row["status"] == "incomplete"
    assert row["total_count"] == 1_250
    assert row["response_count"] == 100
    assert row["incomplete_results"] == 1
    assert row["result_window_truncated"] == 1
    assert row["last_error_code"] is None
    assert store.get_commit_search_coverage(run_id)["search_page_reason_codes"] == {}

    assert store.lease_commit_search_task(task_id)
    store.finish_commit_search_task(
        task_id, status="completed", total_count=1_250, response_count=100
    )
    assert store.list_commit_search_tasks(run_id)[0]["status"] == "completed"
    conn.commit()


def test_completed_tasks_cannot_be_released_or_completed_twice(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    assert store.lease_commit_search_task(task_id)
    store.finish_commit_search_task(task_id, status="completed", total_count=0, response_count=0)
    assert store.lease_commit_search_task(task_id) is False
    with pytest.raises(ValueError, match="must be leased"):
        store.finish_commit_search_task(task_id, status="completed")


def test_stale_lease_recovers_to_pending_without_erasing_attempt_count(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    assert store.lease_commit_search_task(task_id)
    recovered = store.recover_stale_commit_search_tasks("2026-12-10T13:00:00Z")
    assert recovered == 1
    assert store.lease_commit_search_task(task_id)
    row = store.list_commit_search_tasks(run_id)[0]
    assert row["status"] == "leased"
    assert row["attempt_count"] == 2


def test_task_error_field_accepts_only_exception_class_names(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    assert store.lease_commit_search_task(task_id)
    with pytest.raises(ValueError, match="safe exception"):
        store.finish_commit_search_task(task_id, status="failed", error_class="raw error content")


def test_task_reason_code_is_bounded_and_cleared_when_retried(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    assert store.lease_commit_search_task(task_id)
    with pytest.raises(ValueError, match="supported commit-search reason"):
        store.finish_commit_search_task(
            task_id, status="incomplete", error_code="credential_value_must_not_be_saved"
        )

    store.finish_commit_search_task(
        task_id,
        status="incomplete",
        incomplete_results=True,
        error_code="provider_incomplete_results",
    )
    assert store.list_commit_search_tasks(run_id)[0]["last_error_code"] == (
        "provider_incomplete_results"
    )
    assert store.get_commit_search_coverage(run_id)["search_page_reason_codes"] == {
        "provider_incomplete_results": 1
    }
    assert store.lease_commit_search_task(task_id)
    assert store.list_commit_search_tasks(run_id)[0]["last_error_code"] is None


def test_findings_on_one_source_line_keep_distinct_column_identity(task_store):
    _, store, run_id, _ = task_store
    store.upsert_repository(RepoInfo("123", "owner/synthetic-repo", "github_public"))
    records = [
        FindingRecord(
            repo_id="123",
            commit_sha="a" * 40,
            path="settings.py",
            line_start=8,
            line_end=8,
            column_start=12,
            level="HIGH",
            score=90,
            rule_version="test",
            detector_hash="a" * 64,
            evidence_json='{"provider_pattern":"synthetic-a"}',
        ),
        FindingRecord(
            repo_id="123",
            commit_sha="a" * 40,
            path="settings.py",
            line_start=8,
            line_end=8,
            column_start=48,
            level="HIGH",
            score=90,
            rule_version="test",
            detector_hash="a" * 64,
            evidence_json='{"provider_pattern":"synthetic-b"}',
        ),
    ]

    store.commit_unit(
        run_id=run_id,
        repo_id="123",
        sha="a" * 40,
        findings=records,
        status="COMPLETED",
        detector_hash="a" * 64,
    )

    stored = store.list_findings(repo_id="123", run_id=run_id)
    assert [finding.column_start for finding in stored] == [12, 48]


def test_run_claim_recovers_only_stale_search_run_and_preserves_identity(task_store):
    conn, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    store.lease_commit_search_task(task_id)
    conn.execute(
        "UPDATE scan_runs SET status = 'RUNNING', started_at = ? WHERE run_id = ?",
        ("2026-12-10T04:00:00Z", run_id),
    )
    assert store.find_resumable_commit_search_run(stale_before="2026-12-10T06:00:00Z") == run_id
    claimed = store.claim_commit_search_run(
        run_id,
        detector_hash="a" * 64,
        budget_cap=100,
        stale_after=timedelta(hours=6),
    )
    assert claimed["run_id"] == run_id
    assert claimed["window_start"] == "2026-12-10T11:00:00Z"
    assert store.get_commit_search_run(run_id)["status"] == "RUNNING"


def test_run_claim_rejects_active_process_and_detector_change(task_store):
    _, store, run_id, page = task_store
    task_id = store.ensure_commit_search_task(run_id, page)
    store.lease_commit_search_task(task_id)
    with pytest.raises(ValueError, match="not resumable"):
        store.claim_commit_search_run(
            run_id,
            detector_hash="a" * 64,
            budget_cap=100,
        )

    with pytest.raises(ValueError, match="detector code changed"):
        store.claim_commit_search_run(
            run_id,
            detector_hash="b" * 64,
            budget_cap=100,
        )
