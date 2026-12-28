"""Integration checks for the bounded V6 commit-search runner."""

from datetime import UTC, datetime, timedelta
from threading import Event, Lock
from time import sleep

import httpx

from app.github.budget import RequestBudget
from app.github.client import GitHubClient
from app.github.rate_controller import RateLimitController, RateLimitedTransport
from app.monitor.commit_search_runner import CommitSearchConfig, run_commit_search
from app.storage.db import connect, migrate
from app.storage.store import Store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SHA = "a" * 40
REPO = {
    "id": 123,
    "full_name": "owner/synthetic-repo",
    "html_url": "https://github.com/owner/synthetic-repo",
}


def _client(
    *,
    budget: int,
    item_count: int = 1,
    max_concurrent: int | None = None,
    patch_text: str | None = None,
    total_count: int | None = None,
):
    calls = []
    lock = Lock()
    active = 0
    max_active = 0
    overlap_detected = Event()
    shas = [SHA, *(f"{index:040x}" for index in range(2, item_count + 1))]
    search_result = {
        "total_count": item_count if total_count is None else total_count,
        "incomplete_results": False,
        "items": [
            {
                "sha": sha,
                "html_url": f"{REPO['html_url']}/commit/{sha}",
                "url": f"https://api.github.com/repos/owner/synthetic-repo/commits/{sha}",
                "repository": REPO,
                "commit": {"committer": {"date": "2026-12-01T11:00:00Z"}},
            }
            for sha in shas
        ],
    }

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/search/commits":
            return httpx.Response(200, json=search_result)
        if request.url.path.startswith("/repos/owner/synthetic-repo/commits/"):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
                if max_active >= 2:
                    overlap_detected.set()
            if max_concurrent is not None:
                overlap_detected.wait(timeout=1)
            sleep(0.04)
            sha = request.url.path.rsplit("/", 1)[-1]
            detail = {
                "html_url": f"{REPO['html_url']}/commit/{sha}",
                "commit": {"committer": {"date": "2026-12-01T11:00:00Z"}},
                "parents": [],
                "files": [
                    {
                        "filename": "settings.py",
                        "patch": patch_text
                        or '@@ -0,0 +1,1 @@\n+API_TOKEN = "at_7a9d4eb26c8f3510a7d42e9c5b81f603"\n',
                    }
                ],
            }
            with lock:
                active -= 1
            return httpx.Response(200, json=detail)
        return httpx.Response(404, json={"message": "not found"})

    transport = httpx.MockTransport(handler)
    if max_concurrent is not None:
        transport = RateLimitedTransport(
            transport,
            RateLimitController(
                max_concurrent=max_concurrent,
                search_interval_seconds=0,
                max_wait_seconds=1,
            ),
        )

    client = GitHubClient(
        token="synthetic-test-token",
        budget=RequestBudget(max_requests=budget),
        transport=transport,
        sleep=lambda _: None,
    )
    return client, calls, lambda: max_active


def _run(
    tmp_path,
    *,
    request_cap: int,
    item_count: int = 1,
    workers: int = 4,
    max_commits: int = 10,
    max_concurrent: int | None = None,
    patch_text: str | None = None,
    start_page: int = 1,
    max_pages: int = 1,
    total_count: int | None = None,
    on_run_started=None,
):
    conn = connect(str(tmp_path / "v6.sqlite"))
    migrate(conn)
    store = Store(conn, clock=lambda: NOW)
    client, calls, max_active = _client(
        budget=request_cap,
        item_count=item_count,
        max_concurrent=max_concurrent,
        patch_text=patch_text,
        total_count=total_count,
    )
    config = CommitSearchConfig(
        hours=1,
        slice_minutes=60,
        min_slice_minutes=15,
        start_page=start_page,
        max_pages_per_query=max_pages,
        max_commits=max_commits,
        workers=workers,
        max_requests=request_cap,
        max_seconds=60,
        search_interval_seconds=0,
        keywords=("synthetic key incident",),
    )
    result = run_commit_search(
        config,
        client=client,
        store=store,
        clock=lambda: NOW,
        monotonic=lambda: 0.0,
        sleep=lambda _: None,
        on_run_started=on_run_started,
    )
    return result, store, conn, client, calls, max_active


def test_runner_announces_persisted_run_id_before_search_starts(tmp_path):
    announced: list[int] = []
    result, _, conn, client, calls, _ = _run(
        tmp_path,
        request_cap=5,
        on_run_started=announced.append,
    )
    try:
        assert announced == [result.run_id]
        assert calls
    finally:
        client.close()
        conn.close()


def test_runner_persists_commit_provenance_and_finding(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    result, store, conn, client, calls, _ = _run(tmp_path, request_cap=5)
    try:
        assert result.status == "COMPLETED"
        assert result.pages_completed == 1
        assert result.commits_inspected == 1
        assert result.findings >= 1
        assert calls == ["/search/commits", f"/repos/owner/synthetic-repo/commits/{SHA}"]
        task = store.list_commit_search_tasks(result.run_id)[0]
        assert task["status"] == "completed"
        assert store.get_commit_search_sources(result.run_id, "123", SHA)[0]["keyword"] == (
            "synthetic key incident"
        )
        assert result.coverage["coverage_state"] == "COMPLETE_WITHIN_CONFIGURED_BOUNDS"
        assert result.coverage["commits_inspected"] == 1
        assert store.get_run_stats(result.run_id)["commit_search_coverage_json"]
        assert len(store.list_commit_search_tasks(result.run_id)) == 1
        commit = conn.execute(
            "SELECT status, discovery_source FROM run_commits WHERE run_id = ?",
            (result.run_id,),
        ).fetchone()
        assert commit == ("COMPLETED", "github_commit_message_search")
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] >= 1
        assert (
            conn.execute(
                "SELECT requests_sent FROM scan_runs WHERE run_id = ?", (result.run_id,)
            ).fetchone()[0]
            == 2
        )
    finally:
        client.close()
        conn.close()


def test_runner_keeps_distinct_provider_values_on_one_line(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    patch = (
        "@@ -0,0 +1,1 @@\n"
        '+KEYS = ["sk-proj-aB3dEf5Gh7Jk9Lm2Np4Qr6St8Uv0WxYz", '
        '"sk-ant-oat01-A1b2C3d4E5f6G7h8I9j0K1l2"]\n'
    )
    result, store, conn, client, _, _ = _run(tmp_path, request_cap=5, patch_text=patch)
    try:
        findings = store.list_findings(repo_id="123", run_id=result.run_id)
        assert result.findings == 2
        assert len(findings) == 2
        assert len({finding.column_start for finding in findings}) == 2
        assert len({candidate.column_start for candidate in result.local_review_candidates}) == 2
        from app.monitor.local_review import review_scan_candidates

        reviewed = review_scan_candidates(conn, result.run_id, result.local_review_candidates)
        assert reviewed["pass"] == 2
        assert reviewed["reviews_persisted"] == 2
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM local_finding_reviews WHERE run_id = ?", (result.run_id,)
            ).fetchone()[0]
            == 2
        )
    finally:
        client.close()
        conn.close()


def test_runner_plans_only_pages_proven_accessible_by_page_one(tmp_path):
    result, store, conn, client, calls, _ = _run(
        tmp_path,
        request_cap=5,
        max_pages=10,
        total_count=1,
    )
    try:
        tasks = store.list_commit_search_tasks(result.run_id)
        assert [task["page"] for task in tasks] == [1]
        assert [task["status"] for task in tasks] == ["completed"]
        assert result.pages_deferred == 0
        assert result.requests_sent == 2
        assert calls.count("/search/commits") == 1
    finally:
        client.close()
        conn.close()


def test_page_one_is_planning_only_when_requested_range_starts_later(tmp_path):
    result, store, conn, client, calls, _ = _run(
        tmp_path,
        request_cap=5,
        start_page=2,
        max_pages=3,
        total_count=250,
    )
    try:
        tasks = store.list_commit_search_tasks(result.run_id)
        assert [task["page"] for task in tasks] == [1, 2, 3]
        assert all(task["status"] == "completed" for task in tasks)
        assert result.commits_inspected == 1
        assert calls.count("/search/commits") == 3
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM commit_search_task_commits WHERE task_id = ?",
                (tasks[0]["task_id"],),
            ).fetchone()[0]
            == 0
        )
    finally:
        client.close()
        conn.close()


def test_stop_request_preserves_search_page_as_resumable(tmp_path):
    conn = connect(str(tmp_path / "stop.sqlite"))
    migrate(conn)
    store = Store(conn, clock=lambda: NOW)
    client, calls, _ = _client(budget=5, item_count=1)
    checks = iter((False, True))
    config = CommitSearchConfig(
        hours=2,
        slice_minutes=60,
        min_slice_minutes=15,
        max_pages_per_query=1,
        max_commits=10,
        workers=1,
        max_requests=5,
        max_seconds=60,
        search_interval_seconds=0,
        keywords=("synthetic key incident", "another synthetic phrase"),
    )
    try:
        result = run_commit_search(
            config,
            client=client,
            store=store,
            clock=lambda: NOW,
            monotonic=lambda: 0.0,
            sleep=lambda _: None,
            should_stop=lambda: next(checks),
        )
        assert result.status == "PARTIAL"
        assert result.stop_reason == "STOP_REQUESTED"
        assert calls == ["/search/commits"]
        tasks = store.list_commit_search_tasks(result.run_id)
        assert len(tasks) == 4
        assert {task["keyword"] for task in tasks} == set(config.keywords)
        assert sum(task["status"] == "incomplete" for task in tasks) == 1
        assert result.coverage["coverage_state"] == "PARTIAL"
    finally:
        client.close()
        conn.close()


def test_commit_details_run_concurrently_with_shared_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    result, store, conn, client, calls, max_active = _run(
        tmp_path,
        request_cap=10,
        item_count=3,
        workers=3,
        max_concurrent=2,
    )
    try:
        assert result.status == "COMPLETED"
        assert result.commits_inspected == 3
        assert result.requests_sent == 4
        assert max_active() == 2
        assert len([path for path in calls if path.startswith("/repos/")]) == 3
        assert store.get_run_request_counts(result.run_id) == {"commit_detail": 3, "search": 1}
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM run_commits WHERE run_id = ? AND status = 'COMPLETED'",
                (result.run_id,),
            ).fetchone()[0]
            == 3
        )
    finally:
        client.close()
        conn.close()


def test_completed_search_page_is_processed_without_waiting_on_older_page(tmp_path):
    conn = connect(str(tmp_path / "out-of-order.sqlite"))
    migrate(conn)
    store = Store(conn, clock=lambda: NOW)
    fast_page_finished = Event()
    finish_order = []

    def handler(request):
        keyword = request.url.params["q"].split(" ", 1)[0]
        if keyword == "slow":
            fast_page_finished.wait(timeout=1)
        return httpx.Response(
            200,
            json={"total_count": 0, "incomplete_results": False, "items": []},
        )

    client = GitHubClient(
        token="synthetic-test-token",
        budget=RequestBudget(max_requests=4),
        transport=httpx.MockTransport(handler),
        sleep=lambda _: None,
    )
    original_finish = store.finish_commit_search_task

    def finish_and_record(task_id, **kwargs):
        keyword = conn.execute(
            "SELECT keyword FROM commit_search_tasks WHERE task_id = ?", (task_id,)
        ).fetchone()[0]
        original_finish(task_id, **kwargs)
        if kwargs.get("status") == "completed":
            finish_order.append(keyword)
            if keyword == "fast phrase":
                fast_page_finished.set()

    store.finish_commit_search_task = finish_and_record
    config = CommitSearchConfig(
        hours=1,
        slice_minutes=60,
        min_slice_minutes=15,
        max_pages_per_query=1,
        max_commits=0,
        workers=2,
        max_requests=4,
        max_seconds=10,
        search_interval_seconds=0,
        keywords=("slow phrase", "fast phrase"),
    )

    try:
        result = run_commit_search(
            config,
            client=client,
            store=store,
            clock=lambda: NOW,
            monotonic=lambda: 0.0,
            sleep=lambda _: None,
        )

        assert result.status == "COMPLETED"
        assert finish_order == ["fast phrase", "slow phrase"]
    finally:
        client.close()
        conn.close()


def test_concurrent_workers_cannot_exceed_durable_run_request_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    result, store, conn, client, _calls, _ = _run(
        tmp_path,
        request_cap=3,
        item_count=3,
        workers=3,
        max_concurrent=2,
    )
    try:
        assert result.status == "PARTIAL"
        assert result.stop_reason == "REQUEST_BUDGET"
        assert result.requests_sent == 3
        assert (
            conn.execute(
                "SELECT requests_sent FROM scan_runs WHERE run_id = ?", (result.run_id,)
            ).fetchone()[0]
            == 3
        )
        assert store.get_run_request_counts(result.run_id) == {"commit_detail": 2, "search": 1}
        assert store.list_commit_search_tasks(result.run_id)[0]["status"] == "incomplete"
    finally:
        client.close()
        conn.close()


def test_concurrent_worker_batch_respects_commit_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    result, store, conn, client, _calls, _ = _run(
        tmp_path,
        request_cap=10,
        item_count=3,
        workers=3,
        max_commits=2,
        max_concurrent=2,
    )
    try:
        assert result.status == "PARTIAL"
        assert result.stop_reason == "COMMIT_LIMIT"
        assert result.commits_discovered == 2
        assert result.commits_inspected == 2
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM run_commits WHERE run_id = ?", (result.run_id,)
            ).fetchone()[0]
            == 2
        )
        assert store.list_commit_search_tasks(result.run_id)[0]["status"] == "incomplete"
    finally:
        client.close()
        conn.close()


def test_runner_marks_page_incomplete_when_detail_budget_is_exhausted(tmp_path):
    result, store, conn, client, calls, _ = _run(tmp_path, request_cap=1)
    try:
        assert result.status == "PARTIAL"
        assert result.stop_reason == "REQUEST_BUDGET"
        assert result.pages_incomplete == 1
        assert result.commits_discovered == 1
        assert result.commits_inspected == 0
        assert calls == ["/search/commits"]
        task = store.list_commit_search_tasks(result.run_id)[0]
        assert task["status"] == "incomplete"
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT repos_discovered FROM scan_runs WHERE run_id = ?",
                (result.run_id,),
            ).fetchone()[0]
            == 1
        )
    finally:
        client.close()
        conn.close()


def test_runner_resumes_stale_run_and_preserves_request_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    first, store, conn, first_client, first_calls, _ = _run(tmp_path, request_cap=1)
    second_client, second_calls, _ = _client(budget=10)
    try:
        assert first.status == "PARTIAL"
        # Model a process crash after the response, before the task was finalized.
        conn.execute(
            "UPDATE scan_runs SET status = 'RUNNING', started_at = ? WHERE run_id = ?",
            ((NOW - timedelta(hours=7)).isoformat().replace("+00:00", "Z"), first.run_id),
        )
        conn.execute(
            "UPDATE commit_search_tasks SET status = 'leased' WHERE run_id = ?",
            (first.run_id,),
        )
        config = CommitSearchConfig(
            hours=1,
            slice_minutes=60,
            min_slice_minutes=15,
            max_pages_per_query=1,
            max_commits=10,
            max_requests=10,
            max_seconds=60,
            search_interval_seconds=0,
            keywords=("synthetic key incident",),
        )
        resumed = run_commit_search(
            config,
            client=second_client,
            store=store,
            clock=lambda: NOW,
            monotonic=lambda: 0.0,
            sleep=lambda _: None,
            resume_run_id=first.run_id,
        )

        assert resumed.run_id == first.run_id
        assert resumed.status == "COMPLETED"
        assert resumed.requests_sent == 3  # prior search plus resumed search and detail
        assert first_calls == ["/search/commits"]
        assert second_calls == ["/search/commits", f"/repos/owner/synthetic-repo/commits/{SHA}"]
        task = store.list_commit_search_tasks(first.run_id)[0]
        assert task["status"] == "completed"
        assert task["attempt_count"] == 2
        assert (
            conn.execute(
                "SELECT requests_sent FROM scan_runs WHERE run_id = ?", (first.run_id,)
            ).fetchone()[0]
            == 3
        )
        assert (
            conn.execute(
                "SELECT requests FROM run_requests WHERE run_id = ? AND category = 'search'",
                (first.run_id,),
            ).fetchone()[0]
            == 2
        )
        assert (
            conn.execute(
                "SELECT requests FROM run_requests WHERE run_id = ? AND category = 'commit_detail'",
                (first.run_id,),
            ).fetchone()[0]
            == 1
        )
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] >= 1
        run_stats = store.get_run_stats(first.run_id)
        assert run_stats["requests_sent"] == 3
        assert run_stats["commits_inspected"] == 1
    finally:
        first_client.close()
        second_client.close()
        conn.close()


def test_resume_counts_commit_persisted_before_page_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("CODESENTRY_FINGERPRINT_KEY", "synthetic-test-key-material-long-enough-32")
    conn = connect(str(tmp_path / "crash.sqlite"))
    migrate(conn)
    store = Store(conn, clock=lambda: NOW)
    first_client, first_calls, _ = _client(budget=10)
    config = CommitSearchConfig(
        hours=1,
        slice_minutes=60,
        min_slice_minutes=15,
        max_pages_per_query=1,
        max_commits=10,
        max_requests=10,
        max_seconds=60,
        search_interval_seconds=0,
        keywords=("synthetic key incident",),
    )
    original_finish = store.finish_commit_search_task

    def crash_after_commit_checkpoint(task_id, **kwargs):
        raise RuntimeError("simulated process failure")

    store.finish_commit_search_task = crash_after_commit_checkpoint
    try:
        interrupted = run_commit_search(
            config,
            client=first_client,
            store=store,
            clock=lambda: NOW,
            monotonic=lambda: 0.0,
            sleep=lambda _: None,
        )
        assert interrupted.status == "PARTIAL"
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] >= 1
        assert store.list_commit_search_tasks(interrupted.run_id)[0]["status"] == "leased"

        store.finish_commit_search_task = original_finish
        conn.execute(
            "UPDATE scan_runs SET status = 'INTERRUPTED' WHERE run_id = ?",
            (interrupted.run_id,),
        )
        second_client, second_calls, _ = _client(budget=10)
        try:
            resumed = run_commit_search(
                config,
                client=second_client,
                store=store,
                clock=lambda: NOW,
                monotonic=lambda: 0.0,
                sleep=lambda _: None,
                resume_run_id=interrupted.run_id,
            )
            assert resumed.status == "COMPLETED"
            assert resumed.commits_inspected == 1
            assert store.get_run_stats(interrupted.run_id)["commits_inspected"] == 1
            assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] >= 1
            assert second_calls == ["/search/commits"]
            assert first_calls == ["/search/commits", f"/repos/owner/synthetic-repo/commits/{SHA}"]
        finally:
            second_client.close()
    finally:
        store.finish_commit_search_task = original_finish
        first_client.close()
        conn.close()
