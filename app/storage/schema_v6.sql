-- Schema v6: durable, idempotent commit-search page tasks (V6 foundation).
CREATE TABLE IF NOT EXISTS commit_search_tasks (
    task_id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id) ON DELETE CASCADE,
    keyword_set_version TEXT NOT NULL,
    keyword TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    page INTEGER NOT NULL CHECK(page > 0),
    per_page INTEGER NOT NULL CHECK(per_page BETWEEN 1 AND 100),
    query_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'leased', 'completed', 'incomplete', 'failed', 'deferred')),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    total_count INTEGER,
    response_count INTEGER,
    incomplete_results INTEGER NOT NULL DEFAULT 0 CHECK(incomplete_results IN (0, 1)),
    result_window_truncated INTEGER NOT NULL DEFAULT 0 CHECK(result_window_truncated IN (0, 1)),
    last_error_class TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    UNIQUE(run_id, keyword_set_version, keyword, window_start, window_end, page)
);

CREATE INDEX IF NOT EXISTS idx_commit_search_tasks_run_status
    ON commit_search_tasks(run_id, status, task_id);
CREATE INDEX IF NOT EXISTS idx_commit_search_tasks_updated
    ON commit_search_tasks(status, updated_at);
