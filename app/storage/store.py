"""Store API for persisting scan results."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from app.errors import BudgetExhaustedError
from app.storage.db import connect, transaction
from app.storage.versions import DB_SCHEMA_VERSION


class SearchTaskPage(Protocol):
    """Structural page shape needed to persist a search task."""

    keyword_set_version: str
    keyword: str
    window_start: datetime
    window_end: datetime
    page: int
    per_page: int
    query: str


@dataclass
class FindingRecord:
    """A finding record for storage."""

    repo_id: str
    commit_sha: str
    path: str
    line_start: int
    line_end: int
    level: str
    score: float
    rule_version: str
    detector_hash: str
    evidence_json: str
    variable_name: str | None = None
    previous_path: str | None = None
    extraction_method: str | None = None
    finding_id: int | None = None
    status: str = "new"
    first_seen_run: int | None = None
    last_seen_run: int | None = None
    masked_context: str | None = None
    created_at: str | None = None
    origin: str = "diff"
    # Transient only: consumed by local review and never persisted as raw text.
    candidate_value: str | None = field(default=None, repr=False, compare=False)
    # Character offset within the first source line; this is location metadata.
    column_start: int = 0


@dataclass
class RepoInfo:
    """Repository information."""

    repo_id: str
    full_name: str
    source_type: str
    html_url: str | None = None


@dataclass
class RunSummaryRow:
    """Summary row for a repository in a run."""

    repo_id: str
    status: str
    commits_planned: int
    commits_inspected: int
    commits_skipped_known: int
    reason: str | None = None


@dataclass
class InvestigationRow:
    """Investigation metadata."""

    investigation_id: int | None
    run_id: int
    repo_id: str
    ref: str
    head_sha: str
    status: str
    started_at: str
    finished_at: str | None
    total_commits: int | None
    commits_scanned: int
    commits_failed: int
    oldest_sha_scanned: str | None
    newest_sha_scanned: str | None
    reached_root: int
    is_shallow: int
    limit_hit: str
    baseline_files_scanned: int
    baseline_skipped_size: int
    baseline_skipped_binary: int
    baseline_skipped_other: int
    head_scan_truncated: int
    scope: str
    paths_json: str | None
    max_commits: int | None
    max_days: int | None
    max_seconds: int | None
    max_file_kb: int | None
    max_tree_files: int | None
    detector_hash: str


@dataclass(frozen=True)
class ExposureRecord:
    """Exposure record for a unique value."""

    exposure_id: int | None
    investigation_id: int
    repo_id: str
    ref: str
    state: str
    first_seen_commit: str | None
    first_seen_is_lower_bound: int
    last_seen_commit: str | None
    present_at_head: int
    head_sha: str
    head_path: str | None
    head_line: int | None
    locations: int
    max_level: str
    superseded: int
    created_at: str


class Store:
    """Storage operations for scan results."""

    COMMIT_SEARCH_TASK_ERROR_CODES = frozenset(
        {
            "provider_incomplete_results",
            "commit_processing_failed",
            "stop_requested",
            "commit_limit",
            "request_budget",
            "rate_limit",
            "request_failed",
            "invalid_search_response",
            "result_window_unresolved",
            "not_processed_before_run_end",
            "multiple",
        }
    )

    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime]):
        """Initialize store.

        Args:
            conn: Database connection
            clock: Zero-argument callable returning UTC datetime
        """
        self.conn = conn
        self.clock = clock

    def request_reservation_callback(
        self, run_id: int, max_requests: int | None
    ) -> Callable[[str], None] | None:
        """Build a cross-thread/process atomic request reservation for file databases.

        In-memory databases keep the thread-safe in-process budget only, which
        is useful for isolated tests and does not claim restart durability.
        """
        is_postgres = getattr(self.conn, "backend", "sqlite") == "postgres"
        if is_postgres:
            database_path = "postgres"
        else:
            row = self.conn.execute("PRAGMA database_list").fetchone()
            database_path = row[2] if row else ""
        if not database_path:
            return None

        def reserve(request_context: str) -> None:
            category = "search" if "/search/" in request_context else "commit_detail"
            connection = (
                connect()
                if is_postgres
                else sqlite3.connect(database_path, timeout=10, isolation_level=None)
            )
            try:
                with transaction(connection):
                    if max_requests is None:
                        cursor = connection.execute(
                            """UPDATE scan_runs SET requests_sent = requests_sent + 1
                               WHERE run_id = ? AND status = 'RUNNING'""",
                            (run_id,),
                        )
                    else:
                        cursor = connection.execute(
                            """UPDATE scan_runs SET requests_sent = requests_sent + 1
                               WHERE run_id = ? AND status = 'RUNNING' AND requests_sent < ?""",
                            (run_id, max_requests),
                        )
                    if cursor.rowcount != 1:
                        row = connection.execute(
                            "SELECT requests_sent FROM scan_runs WHERE run_id = ?",
                            (run_id,),
                        ).fetchone()
                        used = int(row[0]) if row else 0
                        if max_requests is None:
                            raise RuntimeError("scan run is not active for request accounting")
                        raise BudgetExhaustedError(
                            f"Durable run request budget exhausted: {used}/{max_requests}",
                            budget_type="global",
                            max_requests=max_requests,
                            requests_sent=used,
                        )
                    connection.execute(
                        """INSERT INTO run_requests (run_id, repo_id, category, requests)
                           VALUES (?, '', ?, 1)
                           ON CONFLICT(run_id, repo_id, category)
                           DO UPDATE SET requests = run_requests.requests + 1""",
                        (run_id, category),
                    )
            except Exception:
                if not is_postgres and connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()

        return reserve

    def ensure_commit_search_task(self, run_id: int, page: SearchTaskPage) -> int:
        """Create an idempotent search-page task and return its database ID."""
        now = self.clock().isoformat().replace("+00:00", "Z")
        self.conn.execute(
            """INSERT INTO commit_search_tasks (
                run_id, keyword_set_version, keyword, window_start, window_end,
                page, per_page, query_text, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(run_id, keyword_set_version, keyword, window_start, window_end, page)
            DO NOTHING""",
            (
                run_id,
                page.keyword_set_version,
                page.keyword,
                page.window_start.isoformat().replace("+00:00", "Z"),
                page.window_end.isoformat().replace("+00:00", "Z"),
                page.page,
                page.per_page,
                page.query,
                now,
                now,
            ),
        )
        row = self.conn.execute(
            """SELECT task_id FROM commit_search_tasks
            WHERE run_id = ? AND keyword_set_version = ? AND keyword = ?
              AND window_start = ? AND window_end = ? AND page = ?""",
            (
                run_id,
                page.keyword_set_version,
                page.keyword,
                page.window_start.isoformat().replace("+00:00", "Z"),
                page.window_end.isoformat().replace("+00:00", "Z"),
                page.page,
            ),
        ).fetchone()
        if row is None:
            raise RuntimeError("Search task insert could not be retrieved")
        return int(row[0])

    def lease_commit_search_task(self, task_id: int) -> bool:
        """Lease a retryable task once; completed or already leased work is untouched."""
        now = self.clock().isoformat().replace("+00:00", "Z")
        cursor = self.conn.execute(
            """UPDATE commit_search_tasks
            SET status = 'leased', attempt_count = attempt_count + 1,
                started_at = ?, updated_at = ?, finished_at = NULL,
                last_error_class = NULL, last_error_code = NULL
            WHERE task_id = ? AND status IN ('pending', 'failed', 'deferred', 'incomplete')""",
            (now, now, task_id),
        )
        return cursor.rowcount == 1

    def ensure_and_lease_commit_search_task(self, run_id: int, page: SearchTaskPage) -> int:
        """Atomically ensure and lease one page, returning 0 when it is not claimable."""
        claimed = self.ensure_and_lease_commit_search_tasks(run_id, (page,))
        return claimed[0][1] if claimed else 0

    def ensure_and_lease_commit_search_tasks(
        self, run_id: int, pages: Iterable[SearchTaskPage]
    ) -> list[tuple[SearchTaskPage, int]]:
        """Ensure and lease a small page batch in one database transaction."""
        page_batch = tuple(pages)
        if not page_batch:
            return []
        with transaction(self.conn):
            claimed: list[tuple[SearchTaskPage, int]] = []
            for page in page_batch:
                task_id = self.ensure_commit_search_task(run_id, page)
                if self.lease_commit_search_task(task_id):
                    claimed.append((page, task_id))
            return claimed

    def finish_commit_search_task(
        self,
        task_id: int,
        *,
        status: str,
        total_count: int | None = None,
        response_count: int | None = None,
        incomplete_results: bool = False,
        result_window_truncated: bool = False,
        error_class: str | None = None,
        error_code: str | None = None,
    ) -> None:
        """Persist page outcome without response bodies or candidate values."""
        if status not in {"completed", "incomplete", "failed", "deferred"}:
            raise ValueError("invalid terminal search-task status")
        if total_count is not None and total_count < 0:
            raise ValueError("total_count must be non-negative")
        if response_count is not None and response_count < 0:
            raise ValueError("response_count must be non-negative")
        if error_class and (len(error_class) > 120 or not error_class.isidentifier()):
            raise ValueError("error_class must be a safe exception type name")
        if error_code is not None and error_code not in self.COMMIT_SEARCH_TASK_ERROR_CODES:
            raise ValueError("error_code must be a supported commit-search reason code")
        now = self.clock().isoformat().replace("+00:00", "Z")
        cursor = self.conn.execute(
            """UPDATE commit_search_tasks SET
                status = ?, total_count = ?, response_count = ?,
                incomplete_results = ?, result_window_truncated = ?,
                last_error_class = ?, last_error_code = ?, updated_at = ?, finished_at = ?
            WHERE task_id = ? AND status = 'leased'""",
            (
                status,
                total_count,
                response_count,
                int(incomplete_results),
                int(result_window_truncated),
                error_class,
                error_code,
                now,
                now,
                task_id,
            ),
        )
        if cursor.rowcount != 1:
            raise ValueError("search task must be leased before recording its result")

    def recover_stale_commit_search_tasks(self, stale_before: str) -> int:
        """Return expired leases to pending for safe restart recovery."""
        now = self.clock().isoformat().replace("+00:00", "Z")
        cursor = self.conn.execute(
            """UPDATE commit_search_tasks SET status = 'pending', updated_at = ?
            WHERE status = 'leased' AND updated_at < ?""",
            (now, stale_before),
        )
        return cursor.rowcount

    def recover_commit_search_tasks_for_run(self, run_id: int) -> int:
        """Reset leased tasks after the caller has exclusively claimed a run."""
        now = self.clock().isoformat().replace("+00:00", "Z")
        cursor = self.conn.execute(
            """UPDATE commit_search_tasks SET status = 'pending', updated_at = ?
            WHERE run_id = ? AND status = 'leased'""",
            (now, run_id),
        )
        return cursor.rowcount

    def get_commit_search_run(self, run_id: int) -> dict | None:
        """Get the metadata needed to validate an existing search run."""
        cursor = self.conn.execute(
            """SELECT run_id, source, status, started_at, finished_at,
                      window_start, window_end, requests_sent, budget_cap,
                      detector_hash, repos_discovered
               FROM scan_runs WHERE run_id = ?""",
            (run_id,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip((column[0] for column in cursor.description), row, strict=True))

    def find_resumable_commit_search_run(self, *, stale_before: str) -> int | None:
        """Find the newest partial or stale search run with unfinished ledger work."""
        row = self.conn.execute(
            """SELECT r.run_id
               FROM scan_runs AS r
               WHERE r.source = 'github_search'
                 AND (
                     r.status IN ('PARTIAL', 'INTERRUPTED', 'FAILED')
                     OR (r.status = 'RUNNING' AND r.started_at < ?)
                 )
                 AND EXISTS (
                     SELECT 1 FROM commit_search_tasks AS t
                     WHERE t.run_id = r.run_id
                       AND (
                           t.status IN ('pending', 'leased', 'failed', 'deferred', 'incomplete')
                           OR (t.page = 1 AND t.status IN ('completed', 'incomplete'))
                       )
                 )
               ORDER BY r.started_at DESC, r.run_id DESC LIMIT 1""",
            (stale_before,),
        ).fetchone()
        return int(row[0]) if row else None

    def get_latest_commit_search_window_end(self) -> str | None:
        """Return the last planned end boundary for bounded hourly catch-up."""
        row = self.conn.execute(
            """SELECT window_end FROM scan_runs
               WHERE source = 'github_search' AND window_end IS NOT NULL
               ORDER BY run_id DESC LIMIT 1"""
        ).fetchone()
        return str(row[0]) if row else None

    def get_commit_search_health(self) -> dict:
        """Return safe scheduler/run health metadata without finding contents."""
        if getattr(self.conn, "backend", "sqlite") == "postgres":
            table_rows = self.conn.execute(
                """SELECT table_name FROM information_schema.tables
                   WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"""
            ).fetchall()
        else:
            table_rows = self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        tables = {table_row[0] for table_row in table_rows}
        if "scan_runs" not in tables:
            return {"state": "NO_DATABASE", "latest_run": None, "task_counts": {}}
        row = self.conn.execute(
            """SELECT run_id, status, started_at, finished_at, requests_sent,
                      budget_cap, stop_reason, repos_discovered
               FROM scan_runs WHERE source = 'github_search'
               ORDER BY run_id DESC LIMIT 1"""
        ).fetchone()
        if row is None:
            return {"state": "IDLE", "latest_run": None, "task_counts": {}}
        columns = (
            "run_id",
            "status",
            "started_at",
            "finished_at",
            "requests_sent",
            "budget_cap",
            "stop_reason",
            "repos_discovered",
        )
        latest = dict(zip(columns, row, strict=True))
        task_counts = {}
        if "commit_search_tasks" in tables:
            task_counts = {
                str(status): int(count)
                for status, count in self.conn.execute(
                    """SELECT status, COUNT(*) FROM commit_search_tasks
                       WHERE run_id = ? GROUP BY status ORDER BY status""",
                    (latest["run_id"],),
                ).fetchall()
            }
        run_stat_columns = (
            {row[1] for row in self.conn.execute("PRAGMA table_info(run_stats)")}
            if "run_stats" in tables
            else set()
        )
        coverage_row = (
            self.conn.execute(
                "SELECT commit_search_coverage_json FROM run_stats WHERE run_id = ?",
                (latest["run_id"],),
            ).fetchone()
            if "commit_search_coverage_json" in run_stat_columns
            else None
        )
        coverage = None
        if coverage_row and coverage_row[0]:
            try:
                coverage = json.loads(coverage_row[0])
            except (TypeError, json.JSONDecodeError):
                coverage = None
        return {
            "state": "RUNNING" if latest["status"] == "RUNNING" else "IDLE",
            "latest_run": latest,
            "task_counts": task_counts,
            "coverage": coverage,
        }

    def record_commit_search_task_commit(self, task_id: int, repo_id: str, commit_sha: str) -> None:
        """Retain which search page/keyword surfaced a commit, idempotently."""
        self.record_commit_search_task_commits(task_id, ((repo_id, commit_sha),))

    def record_commit_search_task_commits(
        self, task_id: int, commits: Iterable[tuple[str, str]]
    ) -> None:
        """Persist a page's provenance links in one transaction."""
        valid_commits = [
            (task_id, repo_id, commit_sha)
            for repo_id, commit_sha in commits
            if repo_id and len(commit_sha) == 40
        ]
        if not valid_commits:
            return
        now = self.clock().isoformat().replace("+00:00", "Z")
        with transaction(self.conn):
            self.conn.executemany(
                """INSERT INTO commit_search_task_commits
                   (task_id, repo_id, commit_sha, discovered_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(task_id, repo_id, commit_sha) DO NOTHING""",
                [(*commit, now) for commit in valid_commits],
            )

    def get_commit_search_sources(self, run_id: int, repo_id: str, commit_sha: str) -> list[dict]:
        """Return safe keyword/query provenance for one discovered commit."""
        cursor = self.conn.execute(
            """SELECT t.keyword, t.keyword_set_version, t.window_start, t.window_end,
                      t.page, t.query_text, m.discovered_at
               FROM commit_search_task_commits AS m
               JOIN commit_search_tasks AS t ON t.task_id = m.task_id
               WHERE t.run_id = ? AND m.repo_id = ? AND m.commit_sha = ?
               ORDER BY t.keyword, t.window_start, t.page""",
            (run_id, repo_id, commit_sha),
        )
        return [
            dict(zip((column[0] for column in cursor.description), row, strict=True))
            for row in cursor.fetchall()
        ]

    def get_commit_search_coverage(self, run_id: int) -> dict:
        """Summarize discovered search work and inspected commits without content."""
        task_rows = self.conn.execute(
            """SELECT status, COUNT(*),
                      SUM(incomplete_results), SUM(result_window_truncated)
               FROM commit_search_tasks WHERE run_id = ? GROUP BY status""",
            (run_id,),
        ).fetchall()
        page_counts = {status: int(count) for status, count, _, _ in task_rows}
        incomplete_results = sum(int(row[2] or 0) for row in task_rows)
        truncated_pages = sum(int(row[3] or 0) for row in task_rows)
        reason_rows = self.conn.execute(
            "SELECT last_error_code, COUNT(*) FROM commit_search_tasks "
            "WHERE run_id = ? AND last_error_code IS NOT NULL "
            "GROUP BY last_error_code ORDER BY last_error_code",
            (run_id,),
        ).fetchall()
        commits = self.conn.execute(
            """SELECT COUNT(*),
                      SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN status = 'SKIPPED_KNOWN' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END),
                      COALESCE(SUM(files_inspected), 0),
                      COALESCE(SUM(CASE
                          WHEN files_changed > files_inspected
                          THEN files_changed - files_inspected
                          ELSE 0
                      END), 0)
               FROM run_commits WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        listed = self.conn.execute(
            """SELECT COUNT(*) FROM (
                   SELECT repo_id, commit_sha FROM commit_search_task_commits AS m
                   JOIN commit_search_tasks AS t ON t.task_id = m.task_id
                   WHERE t.run_id = ? GROUP BY repo_id, commit_sha
               )""",
            (run_id,),
        ).fetchone()[0]
        unresolved = sum(
            page_counts.get(state, 0)
            for state in ("incomplete", "failed", "deferred", "pending", "leased")
        )
        coverage_state = (
            "UNKNOWN"
            if not page_counts
            else "PARTIAL"
            if unresolved or incomplete_results or int(commits[3] or 0) > 0
            else "COMPLETE_WITHIN_CONFIGURED_BOUNDS"
        )
        return {
            "coverage_state": coverage_state,
            "search_pages_planned": sum(page_counts.values()),
            "search_pages_completed": page_counts.get("completed", 0),
            "search_pages_incomplete": page_counts.get("incomplete", 0),
            "search_pages_failed": page_counts.get("failed", 0),
            "search_pages_deferred": page_counts.get("deferred", 0),
            "search_pages_pending": page_counts.get("pending", 0) + page_counts.get("leased", 0),
            "search_responses_incomplete": incomplete_results,
            "search_responses_truncated": truncated_pages,
            "search_page_reason_codes": {code: int(count) for code, count in reason_rows},
            "commits_listed": int(listed or 0),
            "commits_inspected": int(commits[1] or 0),
            "commits_skipped_known": int(commits[2] or 0),
            "commits_failed": int(commits[3] or 0),
            "files_analyzed": int(commits[4] or 0),
            "files_unavailable_or_unanalyzed": int(commits[5] or 0),
        }

    def claim_commit_search_run(
        self,
        run_id: int,
        *,
        detector_hash: str,
        budget_cap: int | None,
        stale_after: timedelta = timedelta(hours=6),
    ) -> dict:
        """Atomically claim a resumable run and return its previous metadata.

        A recent RUNNING run is treated as owned by a live process. Old RUNNING
        runs may be reclaimed because the commit-search runner has a much
        shorter configured runtime bound.
        """
        now = self.clock()
        now_text = now.isoformat().replace("+00:00", "Z")
        stale_before = (now - stale_after).isoformat().replace("+00:00", "Z")
        columns = (
            "run_id",
            "source",
            "status",
            "started_at",
            "finished_at",
            "window_start",
            "window_end",
            "requests_sent",
            "budget_cap",
            "detector_hash",
            "repos_discovered",
        )
        with transaction(self.conn):
            other_running = self.conn.execute(
                "SELECT run_id, started_at FROM scan_runs WHERE status = 'RUNNING' AND run_id != ?",
                (run_id,),
            ).fetchall()
            for other_id, started_at in other_running:
                if started_at >= stale_before:
                    raise ValueError(f"another scan run (run_id={other_id}) is currently running")
                self.conn.execute(
                    "UPDATE scan_runs SET status = 'INTERRUPTED', finished_at = ? "
                    "WHERE run_id = ? AND status = 'RUNNING'",
                    (now_text, other_id),
                )
            row = self.conn.execute(
                """SELECT run_id, source, status, started_at, finished_at,
                          window_start, window_end, requests_sent, budget_cap,
                          detector_hash, repos_discovered
                   FROM scan_runs WHERE run_id = ?""",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"commit-search run {run_id} does not exist")
            metadata = dict(zip(columns, row, strict=True))
            if metadata["source"] != "github_search":
                raise ValueError("only github_search runs can be resumed by this runner")
            if metadata["detector_hash"] != detector_hash:
                raise ValueError("detector code changed since this run; start a new scan")

            status = metadata["status"]
            if status == "RUNNING" and metadata["started_at"] < stale_before:
                self.conn.execute(
                    "UPDATE scan_runs SET status = 'INTERRUPTED', finished_at = ? WHERE run_id = ?",
                    (now_text, run_id),
                )
                status = "INTERRUPTED"
            if status not in {"PARTIAL", "INTERRUPTED", "FAILED"}:
                raise ValueError(f"run {run_id} is not resumable (status={status})")

            cursor = self.conn.execute(
                """UPDATE scan_runs SET status = 'RUNNING', started_at = ?, finished_at = NULL,
                       stop_reason = NULL, budget_cap = ?
                   WHERE run_id = ? AND status = ?""",
                (now_text, budget_cap, run_id, status),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"run {run_id} was claimed by another process")
        metadata["status"] = "RUNNING"
        return metadata

    def interrupt_unowned_commit_search_runs(self) -> list[int]:
        """Mark RUNNING commit-search records interrupted while holding its process lock.

        The caller must hold ``CommitSearchLock`` for this database. This keeps
        crash leftovers resumable without guessing from timestamps whether a
        scanner is still active.
        """
        now_text = self.clock().isoformat().replace("+00:00", "Z")
        with transaction(self.conn):
            rows = self.conn.execute(
                "SELECT run_id FROM scan_runs "
                "WHERE source = 'github_search' AND status = 'RUNNING' ORDER BY run_id"
            ).fetchall()
            run_ids = [int(row[0]) for row in rows]
            if run_ids:
                self.conn.executemany(
                    "UPDATE scan_runs SET status = 'INTERRUPTED', finished_at = ?, "
                    "stop_reason = COALESCE(stop_reason, 'PROCESS_EXITED') "
                    "WHERE run_id = ? AND source = 'github_search' AND status = 'RUNNING'",
                    [(now_text, run_id) for run_id in run_ids],
                )
        return run_ids

    def list_commit_search_tasks(self, run_id: int) -> list[dict]:
        """Return task metadata in stable task-ID order."""
        cursor = self.conn.execute(
            "SELECT * FROM commit_search_tasks WHERE run_id = ? ORDER BY task_id",
            (run_id,),
        )
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]

    def get_run_stats(self, run_id: int) -> dict | None:
        """Get persisted aggregate statistics for a run, if available."""
        cursor = self.conn.execute("SELECT * FROM run_stats WHERE run_id = ?", (run_id,))
        row = cursor.fetchone()
        if row is None:
            return None
        return dict(zip((column[0] for column in cursor.description), row, strict=True))

    def summarize_commit_search_run(self, run_id: int) -> dict[str, int]:
        """Rebuild durable commit-search totals from provenance records."""
        commits = self.conn.execute(
            """SELECT COUNT(*),
                      SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN status = 'SKIPPED_KNOWN' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END),
                      COALESCE(SUM(files_inspected), 0),
                      COALESCE(SUM(CASE
                          WHEN files_changed > files_inspected
                          THEN files_changed - files_inspected
                          ELSE 0
                      END), 0),
                      COUNT(DISTINCT repo_id)
               FROM run_commits WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        levels = self.conn.execute(
            """SELECT
                      SUM(CASE WHEN level = 'HIGH' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN level = 'MEDIUM' THEN 1 ELSE 0 END),
                      COUNT(*)
               FROM findings WHERE first_seen_run = ?""",
            (run_id,),
        ).fetchone()
        return {
            "commits_discovered": int(commits[0] or 0),
            "commits_inspected": int(commits[1] or 0),
            "commits_skipped": int(commits[2] or 0),
            "commits_failed": int(commits[3] or 0),
            "files_analyzed": int(commits[4] or 0),
            "files_skipped": int(commits[5] or 0),
            "repos_discovered": int(commits[6] or 0),
            "high_findings": int(levels[0] or 0),
            "medium_findings": int(levels[1] or 0),
            "findings": int(levels[2] or 0),
        }

    def upsert_repository(self, repo: RepoInfo) -> None:
        """Insert or update repository information.

        Args:
            repo: Repository info to store
        """
        now = self.clock().isoformat().replace("+00:00", "Z")

        cursor = self.conn.execute(
            "SELECT first_seen_at FROM repositories WHERE repo_id = ?", (repo.repo_id,)
        )
        row = cursor.fetchone()

        if row:
            self.conn.execute(
                "UPDATE repositories SET full_name = ?, source_type = ?, "
                "html_url = ?, last_seen_at = ? WHERE repo_id = ?",
                (repo.full_name, repo.source_type, repo.html_url, now, repo.repo_id),
            )
        else:
            self.conn.execute(
                "INSERT INTO repositories (repo_id, full_name, source_type, html_url, "
                "first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                (repo.repo_id, repo.full_name, repo.source_type, repo.html_url, now, now),
            )

    def start_run(
        self,
        source: str,
        detector_hash: str,
        rule_version: str | None = None,
        window_start: str | None = None,
        window_end: str | None = None,
        budget_cap: int | None = None,
        config_json: str | None = None,
        initial_search_tasks: tuple[SearchTaskPage, ...] = (),
    ) -> int:
        """Start a new scan run.

        Applies run lock: refuses if another RUNNING run started within 6 hours.
        Marks RUNNING runs older than 6 hours as INTERRUPTED.

        Args:
            source: Run source (local, github_rest, github_search)
            detector_hash: Hash of detector code
            rule_version: Version of detection rules
            window_start: Optional time window start
            window_end: Optional time window end
            budget_cap: Optional request budget cap

        Returns:
            run_id of new run

        Raises:
            ValueError: If another run is currently running
        """
        from datetime import timedelta

        now = self.clock()
        now_str = now.isoformat().replace("+00:00", "Z")
        six_hours_ago = now - timedelta(hours=6)
        six_hours_ago_str = six_hours_ago.isoformat().replace("+00:00", "Z")

        # Serialize the overlap check and inserts across processes. V6 run
        # metadata and every initial search page are created in the same tx.
        with transaction(self.conn):
            cursor = self.conn.execute(
                "SELECT run_id, started_at FROM scan_runs WHERE status = 'RUNNING'"
            )
            for running_id, started_at in cursor.fetchall():
                if started_at >= six_hours_ago_str:
                    raise ValueError(
                        f"Another run (run_id={running_id}) is currently RUNNING. "
                        "Wait for it to complete or mark it INTERRUPTED."
                    )
                self.conn.execute(
                    "UPDATE scan_runs SET status = 'INTERRUPTED', finished_at = ? WHERE run_id = ?",
                    (now_str, running_id),
                )
            cursor = self.conn.execute(
                """INSERT INTO scan_runs
                   (started_at, source, status, window_start, window_end, budget_cap,
                    detector_hash, rule_version, schema_version, config_json)
                   VALUES (?, ?, 'RUNNING', ?, ?, ?, ?, ?, ?, ?)""",
                (
                    now_str,
                    source,
                    window_start,
                    window_end,
                    budget_cap,
                    detector_hash,
                    rule_version,
                    DB_SCHEMA_VERSION,
                    config_json,
                ),
            )
            run_id = int(cursor.lastrowid)
            for page in initial_search_tasks:
                self.ensure_commit_search_task(run_id, page)
        return run_id

    def finish_run(
        self,
        run_id: int,
        status: str,
        repos_discovered: int = 0,
        requests_sent: int = 0,
        probe_requests: int = 0,
        stop_reason: str | None = None,
    ) -> None:
        """Finish a scan run.

        Args:
            run_id: Run to finish
            status: Final status (COMPLETED, PARTIAL, FAILED, INTERRUPTED)
            repos_discovered: Number of repositories discovered
            requests_sent: Number of API requests sent
            probe_requests: Number of probe requests sent
            stop_reason: Optional reason for stopping
        """
        now = self.clock().isoformat().replace("+00:00", "Z")

        self.conn.execute(
            "UPDATE scan_runs SET finished_at = ?, status = ?, repos_discovered = ?, "
            "requests_sent = ?, probe_requests = ?, stop_reason = ? WHERE run_id = ?",
            (now, status, repos_discovered, requests_sent, probe_requests, stop_reason, run_id),
        )

    def add_run_api_requests(self, run_id: int, requests: int) -> None:
        """Checkpoint outbound API attempts immediately after a request returns."""
        if requests < 0:
            raise ValueError("requests cannot be negative")
        if requests:
            self.conn.execute(
                "UPDATE scan_runs SET requests_sent = requests_sent + ? WHERE run_id = ?",
                (requests, run_id),
            )

    def record_repo_result(
        self,
        run_id: int,
        repo_id: str,
        status: str,
        commits_planned: int,
        commits_inspected: int,
        commits_skipped_known: int,
        reason: str | None = None,
    ) -> None:
        """Record result for a repository in a run.

        Args:
            run_id: Run ID
            repo_id: Repository ID
            status: Repository status
            commits_planned: Number of commits planned
            commits_inspected: Number of commits inspected
            commits_skipped_known: Number of known commits skipped
            reason: Optional reason for status
        """
        self.conn.execute(
            "INSERT INTO run_repositories (run_id, repo_id, status, reason, "
            "commits_planned, commits_inspected, commits_skipped_known) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(run_id, repo_id) DO UPDATE SET "
            "status = excluded.status, reason = excluded.reason, "
            "commits_planned = excluded.commits_planned, "
            "commits_inspected = excluded.commits_inspected, "
            "commits_skipped_known = excluded.commits_skipped_known",
            (
                run_id,
                repo_id,
                status,
                reason,
                commits_planned,
                commits_inspected,
                commits_skipped_known,
            ),
        )

    def is_commit_processed(self, repo_id: str, sha: str, detector_hash: str | None = None) -> bool:
        """Check if a commit has been processed.

        Args:
            repo_id: Repository ID
            sha: Commit SHA
            detector_hash: If provided, also check hash matches

        Returns:
            True if commit is COMPLETED (and hash matches if provided)
        """
        if detector_hash:
            cursor = self.conn.execute(
                "SELECT status FROM commits_processed "
                "WHERE repo_id = ? AND commit_sha = ? AND detector_hash = ? AND status = 'COMPLETED'",
                (repo_id, sha, detector_hash),
            )
        else:
            cursor = self.conn.execute(
                "SELECT status FROM commits_processed "
                "WHERE repo_id = ? AND commit_sha = ? AND status = 'COMPLETED'",
                (repo_id, sha),
            )
        return cursor.fetchone() is not None

    def commit_unit(
        self,
        run_id: int,
        repo_id: str,
        sha: str,
        findings: list[FindingRecord],
        status: str,
        unresolved_files: int = 0,
        mark_complete: bool = True,
        commit_metadata: dict | None = None,
        credential_observations: list[tuple[object, object]] | None = None,
        detector_hash: str | None = None,
    ) -> None:
        """Store findings and mark commit as processed in one transaction.

        This enforces safety invariant I2: a commit is marked COMPLETED only
        in the same transaction that stores its findings.

        Args:
            run_id: Run ID
            repo_id: Repository ID
            sha: Commit SHA
            findings: List of findings
            status: Commit status (COMPLETED or FAILED)
            unresolved_files: Number of unresolved files
            mark_complete: Whether to mark commit in commits_processed (False for path-scoped)
            commit_metadata: Optional run-level commit provenance to persist atomically
            credential_observations: Optional (identity, occurrence) pairs. Only
                fingerprints and redacted occurrence metadata are persisted.
            detector_hash: Assessment version to persist even if this commit
                produced no findings.
        """
        now = self.clock().isoformat().replace("+00:00", "Z")

        with transaction(self.conn):
            if credential_observations:
                from app.verification.storage import VerificationStore

                verification_store = VerificationStore(self.conn)
                for identity, occurrence in credential_observations:
                    credential_id = verification_store.save_credential(identity)
                    verification_store.save_occurrence(occurrence, credential_id)

            if commit_metadata is not None:
                self.save_run_commit(run_id, repo_id, commit_metadata)

            # Upsert findings
            for finding in findings:
                # Get origin from finding or default to 'diff'
                origin = finding.origin

                cursor = self.conn.execute(
                    "SELECT finding_id, status FROM findings "
                    "WHERE repo_id = ? AND commit_sha = ? AND path = ? "
                    "AND line_start = ? AND line_end = ? AND column_start = ?",
                    (
                        repo_id,
                        sha,
                        finding.path,
                        finding.line_start,
                        finding.line_end,
                        finding.column_start,
                    ),
                )
                existing = cursor.fetchone()

                if existing:
                    # Refresh current assessment and redacted context after a detector
                    # or reporting-gate revision; preserve the operator review status.
                    self.conn.execute(
                        "UPDATE findings SET last_seen_run = ?, variable_name = ?, "
                        "extraction_method = ?, level = ?, score = ?, rule_version = ?, "
                        "detector_hash = ?, evidence_json = ?, masked_context = ?, origin = ? "
                        "WHERE finding_id = ?",
                        (
                            run_id,
                            finding.variable_name,
                            finding.extraction_method,
                            finding.level,
                            finding.score,
                            finding.rule_version,
                            finding.detector_hash,
                            finding.evidence_json,
                            finding.masked_context,
                            origin,
                            existing[0],
                        ),
                    )
                else:
                    # Insert new finding (E06: include masked_context)
                    self.conn.execute(
                        "INSERT INTO findings (repo_id, commit_sha, path, previous_path, "
                        "line_start, line_end, column_start, variable_name, extraction_method, "
                        "level, score, rule_version, detector_hash, evidence_json, "
                        "status, first_seen_run, last_seen_run, created_at, origin, masked_context) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            repo_id,
                            sha,
                            finding.path,
                            finding.previous_path,
                            finding.line_start,
                            finding.line_end,
                            finding.column_start,
                            finding.variable_name,
                            finding.extraction_method,
                            finding.level,
                            finding.score,
                            finding.rule_version,
                            finding.detector_hash,
                            finding.evidence_json,
                            finding.status,
                            run_id,
                            run_id,
                            now,
                            origin,
                            finding.masked_context,
                        ),
                    )

            # Mark commit as processed only if mark_complete is True
            if mark_complete:
                self.conn.execute(
                    "INSERT INTO commits_processed (repo_id, commit_sha, run_id, status, "
                    "unresolved_files, findings_count, processed_at, detector_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(repo_id, commit_sha) DO UPDATE SET "
                    "run_id = excluded.run_id, status = excluded.status, "
                    "unresolved_files = excluded.unresolved_files, "
                    "findings_count = excluded.findings_count, "
                    "processed_at = excluded.processed_at, "
                    "detector_hash = excluded.detector_hash",
                    (
                        repo_id,
                        sha,
                        run_id,
                        status,
                        unresolved_files,
                        len(findings),
                        now,
                        detector_hash
                        if detector_hash is not None
                        else (findings[0].detector_hash if findings else ""),
                    ),
                )

    def get_checkpoint(self, repo_id: str, ref: str) -> str | None:
        """Get checkpoint for a repository ref.

        Args:
            repo_id: Repository ID
            ref: Git ref (e.g., "main")

        Returns:
            Last processed SHA, or None if no checkpoint
        """
        cursor = self.conn.execute(
            "SELECT last_sha FROM checkpoints WHERE repo_id = ? AND ref = ?", (repo_id, ref)
        )
        row = cursor.fetchone()
        return row[0] if row else None

    def advance_checkpoint(
        self, run_id: int, repo_id: str, ref: str, head_sha: str, range_shas: list[str]
    ) -> None:
        """Advance checkpoint for a repository ref.

        Verifies all commits in range are COMPLETED before advancing.

        Args:
            run_id: Run ID
            repo_id: Repository ID
            ref: Git ref
            head_sha: New checkpoint SHA
            range_shas: All SHAs in the processed range

        Raises:
            ValueError: If any commit in range is not COMPLETED
        """
        # Verify all commits are completed
        for sha in range_shas:
            cursor = self.conn.execute(
                "SELECT status FROM commits_processed WHERE repo_id = ? AND commit_sha = ?",
                (repo_id, sha),
            )
            row = cursor.fetchone()
            if not row or row[0] != "COMPLETED":
                raise ValueError(f"Cannot advance checkpoint: commit {sha} is not COMPLETED")

        now = self.clock().isoformat().replace("+00:00", "Z")

        self.conn.execute(
            "INSERT INTO checkpoints (repo_id, ref, last_sha, updated_run, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(repo_id, ref) DO UPDATE SET "
            "last_sha = excluded.last_sha, updated_run = excluded.updated_run, "
            "updated_at = excluded.updated_at",
            (repo_id, ref, head_sha, run_id, now),
        )

    def list_findings(
        self,
        level: str | None = None,
        status: str | None = None,
        repo_id: str | None = None,
        run_id: int | None = None,
    ) -> list[FindingRecord]:
        """List findings with optional filters.

        Args:
            level: Filter by level (HIGH, MEDIUM, LOW)
            status: Filter by status
            repo_id: Filter by repository
            run_id: Filter by run

        Returns:
            List of findings
        """
        query = "SELECT * FROM findings WHERE 1=1"
        params = []

        if level:
            query += " AND level = ?"
            params.append(level)
        if status:
            query += " AND status = ?"
            params.append(status)
        if repo_id:
            query += " AND repo_id = ?"
            params.append(repo_id)
        if run_id:
            query += " AND (first_seen_run = ? OR last_seen_run = ?)"
            params.extend([run_id, run_id])

        query += " ORDER BY finding_id"

        cursor = self.conn.execute(query, params)
        findings = []
        for row in cursor.fetchall():
            findings.append(
                FindingRecord(
                    finding_id=row[0],
                    repo_id=row[1],
                    commit_sha=row[2],
                    path=row[3],
                    previous_path=row[4],
                    line_start=row[5],
                    line_end=row[6],
                    column_start=row[7],
                    variable_name=row[8],
                    extraction_method=row[9],
                    level=row[10],
                    score=row[11],
                    rule_version=row[12],
                    detector_hash=row[13],
                    evidence_json=row[14],
                    status=row[15],
                    first_seen_run=row[16],
                    last_seen_run=row[17],
                    created_at=row[18],
                )
            )
        return findings

    def set_finding_status(self, finding_id: int, new_status: str, note: str | None = None) -> None:
        """Change finding status and record review action.

        Args:
            finding_id: Finding ID
            new_status: New status
            note: Optional review note (max 500 characters)

        Raises:
            ValueError: If status is invalid or note too long
        """
        valid_statuses = ["new", "likely_true_positive", "false_positive", "resolved", "reopened"]
        if new_status not in valid_statuses:
            raise ValueError(f"Invalid status: {new_status}")

        if note and len(note) > 500:
            raise ValueError("Note must be 500 characters or less")

        # Get current status
        cursor = self.conn.execute(
            "SELECT status FROM findings WHERE finding_id = ?", (finding_id,)
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError(f"Finding {finding_id} not found")

        old_status = row[0]
        now = self.clock().isoformat().replace("+00:00", "Z")

        with transaction(self.conn):
            # Update finding status
            self.conn.execute(
                "UPDATE findings SET status = ? WHERE finding_id = ?", (new_status, finding_id)
            )

            # Record review action
            self.conn.execute(
                "INSERT INTO review_actions (finding_id, old_status, new_status, note, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (finding_id, old_status, new_status, note, now),
            )

    def start_investigation(
        self,
        run_id: int,
        repo_id: str,
        ref: str,
        head_sha: str,
        limits: dict,
        scope: str,
        paths: list[str] | None,
        detector_hash: str,
    ) -> int:
        """Start a new investigation."""
        import json

        now = self.clock().isoformat().replace("+00:00", "Z")
        paths_json = json.dumps(paths) if paths else None

        cursor = self.conn.execute(
            "INSERT INTO investigations (run_id, repo_id, ref, head_sha, status, started_at, "
            "scope, paths_json, max_commits, max_days, max_seconds, max_file_kb, max_tree_files, detector_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                repo_id,
                ref,
                head_sha,
                "RUNNING",
                now,
                scope,
                paths_json,
                limits.get("max_commits"),
                limits.get("max_days"),
                limits.get("max_seconds"),
                limits.get("max_file_kb"),
                limits.get("max_tree_files"),
                detector_hash,
            ),
        )
        return cursor.lastrowid

    def finish_investigation(self, investigation_id: int, status: str, stats: dict) -> None:
        """Finish an investigation with stats."""
        now = self.clock().isoformat().replace("+00:00", "Z")

        self.conn.execute(
            "UPDATE investigations SET status = ?, finished_at = ?, "
            "total_commits = ?, commits_scanned = ?, commits_failed = ?, "
            "oldest_sha_scanned = ?, newest_sha_scanned = ?, reached_root = ?, "
            "is_shallow = ?, limit_hit = ?, baseline_files_scanned = ?, "
            "baseline_skipped_size = ?, baseline_skipped_binary = ?, "
            "baseline_skipped_other = ?, head_scan_truncated = ? "
            "WHERE investigation_id = ?",
            (
                status,
                now,
                stats.get("total_commits"),
                stats.get("commits_scanned", 0),
                stats.get("commits_failed", 0),
                stats.get("oldest_sha_scanned"),
                stats.get("newest_sha_scanned"),
                stats.get("reached_root", 0),
                stats.get("is_shallow", 0),
                stats.get("limit_hit", "NONE"),
                stats.get("baseline_files_scanned", 0),
                stats.get("baseline_skipped_size", 0),
                stats.get("baseline_skipped_binary", 0),
                stats.get("baseline_skipped_other", 0),
                stats.get("head_scan_truncated", 0),
                investigation_id,
            ),
        )

    def save_exposures(
        self,
        investigation_id: int,
        repo_id: str,
        ref: str,
        exposure_records: list,
        finding_keys_by_exposure: dict,
    ) -> None:
        """Save exposures and supersede old ones."""
        now = self.clock().isoformat().replace("+00:00", "Z")

        with transaction(self.conn):
            # Mark old exposures as superseded
            self.conn.execute(
                "UPDATE exposures SET superseded = 1 "
                "WHERE repo_id = ? AND ref = ? AND superseded = 0",
                (repo_id, ref),
            )

            # Insert new exposures
            for exp in exposure_records:
                cursor = self.conn.execute(
                    "INSERT INTO exposures (investigation_id, repo_id, ref, state, "
                    "first_seen_commit, first_seen_is_lower_bound, last_seen_commit, "
                    "present_at_head, head_sha, head_path, head_line, locations, max_level, "
                    "superseded, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                    (
                        investigation_id,
                        repo_id,
                        ref,
                        exp.state,
                        exp.first_seen_commit,
                        exp.first_seen_is_lower_bound,
                        exp.last_seen_commit,
                        exp.present_at_head,
                        exp.head_sha,
                        exp.head_path,
                        exp.head_line,
                        exp.locations,
                        exp.max_level,
                        now,
                    ),
                )
                exposure_id = cursor.lastrowid

                # Update findings with exposure_id
                for key in finding_keys_by_exposure.get(exp, []):
                    self.conn.execute(
                        "UPDATE findings SET exposure_id = ? "
                        "WHERE repo_id = ? AND commit_sha = ? AND path = ? "
                        "AND line_start = ? AND line_end = ?",
                        (exposure_id, key[0], key[1], key[2], key[3], key[4]),
                    )

    def list_exposures(
        self,
        state: str | None = None,
        repo: str | None = None,
        investigation_id: int | None = None,
        include_superseded: bool = False,
    ):
        """List exposures with optional filters."""
        query = "SELECT * FROM exposures WHERE 1=1"
        params = []

        if state:
            query += " AND state = ?"
            params.append(state)
        if repo:
            query += " AND repo_id = ?"
            params.append(repo)
        if investigation_id:
            query += " AND investigation_id = ?"
            params.append(investigation_id)
        if not include_superseded:
            query += " AND superseded = 0"

        cursor = self.conn.execute(query, params)
        return cursor.fetchall()

    def list_investigations(self, repo: str | None = None):
        """List investigations with optional repo filter."""
        if repo:
            cursor = self.conn.execute(
                "SELECT * FROM investigations WHERE repo_id = ? ORDER BY investigation_id DESC",
                (repo,),
            )
        else:
            cursor = self.conn.execute(
                "SELECT * FROM investigations ORDER BY investigation_id DESC"
            )
        return cursor.fetchall()

    def save_run_stats(self, run_id: int, stats: dict) -> None:
        """Save run statistics (V5.1).

        Args:
            run_id: Run ID
            stats: Dictionary with run statistics fields
        """
        self.conn.execute(
            """INSERT INTO run_stats (
                run_id, requested_repos, discovered_repos, eligible_repos, selected_repos,
                started_repos, completed_repos, partial_repos, failed_repos, skipped_repos,
                not_started_repos, no_activity_repos, commits_discovered, commits_inspected,
                commits_skipped, commits_failed, files_considered, files_prioritized,
                files_fetched, files_analyzed, files_skipped, candidates, high_findings,
                medium_findings, low_candidates, retries, rate_limit_events,
                requests_budget_cap, requests_sent, filter_drops_json, bottleneck,
                commit_search_coverage_json, worker_peak
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                requested_repos = excluded.requested_repos,
                discovered_repos = excluded.discovered_repos,
                eligible_repos = excluded.eligible_repos,
                selected_repos = excluded.selected_repos,
                started_repos = excluded.started_repos,
                completed_repos = excluded.completed_repos,
                partial_repos = excluded.partial_repos,
                failed_repos = excluded.failed_repos,
                skipped_repos = excluded.skipped_repos,
                not_started_repos = excluded.not_started_repos,
                no_activity_repos = excluded.no_activity_repos,
                commits_discovered = excluded.commits_discovered,
                commits_inspected = excluded.commits_inspected,
                commits_skipped = excluded.commits_skipped,
                commits_failed = excluded.commits_failed,
                files_considered = excluded.files_considered,
                files_prioritized = excluded.files_prioritized,
                files_fetched = excluded.files_fetched,
                files_analyzed = excluded.files_analyzed,
                files_skipped = excluded.files_skipped,
                candidates = excluded.candidates,
                high_findings = excluded.high_findings,
                medium_findings = excluded.medium_findings,
                low_candidates = excluded.low_candidates,
                retries = excluded.retries,
                rate_limit_events = excluded.rate_limit_events,
                requests_budget_cap = excluded.requests_budget_cap,
                requests_sent = excluded.requests_sent,
                filter_drops_json = excluded.filter_drops_json,
                bottleneck = excluded.bottleneck,
                commit_search_coverage_json = excluded.commit_search_coverage_json,
                worker_peak = excluded.worker_peak""",
            (
                run_id,
                stats.get("requested_repos", 0),
                stats.get("discovered_repos", 0),
                stats.get("eligible_repos", 0),
                stats.get("selected_repos", 0),
                stats.get("started_repos", 0),
                stats.get("completed_repos", 0),
                stats.get("partial_repos", 0),
                stats.get("failed_repos", 0),
                stats.get("skipped_repos", 0),
                stats.get("not_started_repos", 0),
                stats.get("no_activity_repos", 0),
                stats.get("commits_discovered", 0),
                stats.get("commits_inspected", 0),
                stats.get("commits_skipped", 0),
                stats.get("commits_failed", 0),
                stats.get("files_considered", 0),
                stats.get("files_prioritized", 0),
                stats.get("files_fetched", 0),
                stats.get("files_analyzed", 0),
                stats.get("files_skipped", 0),
                stats.get("candidates", 0),
                stats.get("high_findings", 0),
                stats.get("medium_findings", 0),
                stats.get("low_candidates", 0),
                stats.get("retries", 0),
                stats.get("rate_limit_events", 0),
                stats.get("requests_budget_cap"),
                stats.get("requests_sent", 0),
                stats.get("filter_drops_json"),
                stats.get("bottleneck"),
                stats.get("commit_search_coverage_json"),
                stats.get("worker_peak", 0),
            ),
        )

    def add_request_counts(self, run_id: int, repo_id: str, category: str, requests: int) -> None:
        """Add request counts for a category (V5.1).

        Args:
            run_id: Run ID
            repo_id: Repository ID (empty string for unattributed)
            category: Request category
            requests: Number of requests
        """
        cursor = self.conn.execute(
            "SELECT requests FROM run_requests WHERE run_id = ? AND repo_id = ? AND category = ?",
            (run_id, repo_id, category),
        )
        row = cursor.fetchone()
        if row:
            self.conn.execute(
                "UPDATE run_requests SET requests = requests + ? WHERE run_id = ? AND repo_id = ? AND category = ?",
                (requests, run_id, repo_id, category),
            )
        else:
            self.conn.execute(
                "INSERT INTO run_requests (run_id, repo_id, category, requests) VALUES (?, ?, ?, ?)",
                (run_id, repo_id, category, requests),
            )

    def get_run_request_counts(self, run_id: int) -> dict[str, int]:
        """Return per-category counts aggregated across repositories."""
        rows = self.conn.execute(
            "SELECT category, SUM(requests) FROM run_requests WHERE run_id = ? GROUP BY category",
            (run_id,),
        ).fetchall()
        return {str(category): int(count or 0) for category, count in rows}

    def set_run_request_count(self, run_id: int, category: str, requests: int) -> None:
        """Set an absolute aggregate request count for one run category."""
        if requests < 0:
            raise ValueError("requests cannot be negative")
        self.conn.execute(
            """INSERT INTO run_requests (run_id, repo_id, category, requests)
               VALUES (?, '', ?, ?)
               ON CONFLICT(run_id, repo_id, category)
               DO UPDATE SET requests = excluded.requests""",
            (run_id, category, requests),
        )

    def save_run_commit(self, run_id: int, repo_id: str, commit: dict) -> None:
        """Save commit-level details (V5.1).

        Args:
            run_id: Run ID
            repo_id: Repository ID
            commit: Dictionary with commit fields
        """
        self.conn.execute(
            """INSERT INTO run_commits (
                run_id, repo_id, commit_sha, ref_name, parents_json, committed_at,
                status, files_changed, files_inspected, fully_covered,
                commit_url, discovery_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, repo_id, commit_sha) DO UPDATE SET
                ref_name = excluded.ref_name,
                parents_json = excluded.parents_json,
                committed_at = excluded.committed_at,
                status = excluded.status,
                files_changed = excluded.files_changed,
                files_inspected = excluded.files_inspected,
                fully_covered = excluded.fully_covered,
                commit_url = excluded.commit_url,
                discovery_source = excluded.discovery_source""",
            (
                run_id,
                repo_id,
                commit["commit_sha"],
                commit.get("ref_name"),
                commit.get("parents_json"),
                commit.get("committed_at"),
                commit["status"],
                commit.get("files_changed", 0),
                commit.get("files_inspected", 0),
                commit.get("fully_covered", 0),
                commit.get("commit_url"),
                commit.get("discovery_source", "unknown"),
            ),
        )

    def list_run_commits(self, run_id: int) -> list[dict]:
        """Return commit provenance already associated with a scan run."""
        cursor = self.conn.execute(
            "SELECT repo_id, commit_sha, status FROM run_commits WHERE run_id = ?",
            (run_id,),
        )
        return [
            dict(zip((column[0] for column in cursor.description), row, strict=True))
            for row in cursor.fetchall()
        ]

    def save_run_file(self, run_id: int, repo_id: str, commit_sha: str, file: dict) -> None:
        """Save file-level details (V5.1).

        Args:
            run_id: Run ID
            repo_id: Repository ID
            commit_sha: Commit SHA
            file: Dictionary with file fields
        """
        self.conn.execute(
            """INSERT INTO run_files (
                run_id, repo_id, commit_sha, path, previous_path, change_type,
                tier, reasons_json, retrieval, size_bytes, scan_status,
                skip_class, skip_reason, escalation_reason, lines_mapped, candidates
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, repo_id, commit_sha, path) DO UPDATE SET
                previous_path = excluded.previous_path,
                change_type = excluded.change_type,
                tier = excluded.tier,
                reasons_json = excluded.reasons_json,
                retrieval = excluded.retrieval,
                size_bytes = excluded.size_bytes,
                scan_status = excluded.scan_status,
                skip_class = excluded.skip_class,
                skip_reason = excluded.skip_reason,
                escalation_reason = excluded.escalation_reason,
                lines_mapped = excluded.lines_mapped,
                candidates = excluded.candidates""",
            (
                run_id,
                repo_id,
                commit_sha,
                file["path"],
                file.get("previous_path"),
                file["change_type"],
                file["tier"],
                file["reasons_json"],
                file["retrieval"],
                file.get("size_bytes"),
                file["scan_status"],
                file.get("skip_class"),
                file.get("skip_reason"),
                file.get("escalation_reason"),
                file.get("lines_mapped", 1),
                file.get("candidates", 0),
            ),
        )

    def add_coverage_event(
        self, run_id: int, repo_id: str, kind: str, detail: str | None = None
    ) -> None:
        """Add a coverage event (V5.1).

        Args:
            run_id: Run ID
            repo_id: Repository ID
            kind: Event kind
            detail: Optional detail text (max 300 chars)
        """
        now = self.clock().isoformat().replace("+00:00", "Z")
        if detail and len(detail) > 300:
            detail = detail[:300]
        self.conn.execute(
            "INSERT INTO coverage_events (run_id, repo_id, kind, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (run_id, repo_id, kind, detail, now),
        )

    def set_repo_outcome(self, run_id: int, repo_id: str, outcome: str) -> None:
        """Set repository outcome (V5.1).

        Args:
            run_id: Run ID
            repo_id: Repository ID
            outcome: Outcome value
        """
        self.conn.execute(
            "UPDATE run_repositories SET outcome = ? WHERE run_id = ? AND repo_id = ?",
            (outcome, run_id, repo_id),
        )


def compute_run_status(repo_statuses: list[str], budget_exhausted: bool) -> str:
    """Compute overall run status from repository statuses.

    Args:
        repo_statuses: List of repository status values
        budget_exhausted: Whether budget was exhausted

    Returns:
        Overall status (COMPLETED, PARTIAL, or FAILED)
    """
    if not repo_statuses:
        return "PARTIAL" if budget_exhausted else "FAILED"

    if all(s == "COMPLETED" for s in repo_statuses):
        return "COMPLETED"

    if any(s == "FAILED" for s in repo_statuses):
        return "PARTIAL"

    if any(s in ("PARTIAL", "BUDGET_EXHAUSTED", "NOT_STARTED") for s in repo_statuses):
        return "PARTIAL"

    return "PARTIAL"
