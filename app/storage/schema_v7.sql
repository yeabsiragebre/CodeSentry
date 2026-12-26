-- Schema v7: commit-search provenance and durable coverage telemetry.
ALTER TABLE run_stats ADD COLUMN commit_search_coverage_json TEXT;
ALTER TABLE run_stats ADD COLUMN worker_peak INTEGER NOT NULL DEFAULT 0;

CREATE TABLE commit_search_task_commits (
    task_id INTEGER NOT NULL REFERENCES commit_search_tasks(task_id) ON DELETE CASCADE,
    repo_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL CHECK(length(commit_sha) = 40),
    discovered_at TEXT NOT NULL,
    PRIMARY KEY(task_id, repo_id, commit_sha)
);

CREATE INDEX idx_search_task_commits_commit
    ON commit_search_task_commits(repo_id, commit_sha);
