-- Schema v3: Multi-repository scanning telemetry and evidence (V5.1)
-- Creates new tables and adds columns to existing tables

-- Run statistics per scan run
CREATE TABLE IF NOT EXISTS run_stats(
    run_id INTEGER PRIMARY KEY REFERENCES scan_runs(run_id),
    requested_repos INTEGER NOT NULL DEFAULT 0,
    discovered_repos INTEGER NOT NULL DEFAULT 0,
    eligible_repos INTEGER NOT NULL DEFAULT 0,
    selected_repos INTEGER NOT NULL DEFAULT 0,
    started_repos INTEGER NOT NULL DEFAULT 0,
    completed_repos INTEGER NOT NULL DEFAULT 0,
    partial_repos INTEGER NOT NULL DEFAULT 0,
    failed_repos INTEGER NOT NULL DEFAULT 0,
    skipped_repos INTEGER NOT NULL DEFAULT 0,
    not_started_repos INTEGER NOT NULL DEFAULT 0,
    no_activity_repos INTEGER NOT NULL DEFAULT 0,
    commits_discovered INTEGER NOT NULL DEFAULT 0,
    commits_inspected INTEGER NOT NULL DEFAULT 0,
    commits_skipped INTEGER NOT NULL DEFAULT 0,
    commits_failed INTEGER NOT NULL DEFAULT 0,
    files_considered INTEGER NOT NULL DEFAULT 0,
    files_prioritized INTEGER NOT NULL DEFAULT 0,
    files_fetched INTEGER NOT NULL DEFAULT 0,
    files_analyzed INTEGER NOT NULL DEFAULT 0,
    files_skipped INTEGER NOT NULL DEFAULT 0,
    candidates INTEGER NOT NULL DEFAULT 0,
    high_findings INTEGER NOT NULL DEFAULT 0,
    medium_findings INTEGER NOT NULL DEFAULT 0,
    low_candidates INTEGER NOT NULL DEFAULT 0,
    retries INTEGER NOT NULL DEFAULT 0,
    rate_limit_events INTEGER NOT NULL DEFAULT 0,
    requests_budget_cap INTEGER,
    requests_sent INTEGER NOT NULL DEFAULT 0,
    filter_drops_json TEXT,
    bottleneck TEXT
);

-- Request counts by category and repository
CREATE TABLE IF NOT EXISTS run_requests(
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
    repo_id TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL CHECK(category IN ('search','commit_list','commit_detail','content','compare','rate_limit_probe','other')),
    requests INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id, repo_id, category)
);

-- Commit-level details for each run
CREATE TABLE IF NOT EXISTS run_commits(
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
    commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
    ref_name TEXT,
    parents_json TEXT,
    committed_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('COMPLETED','PARTIAL','FAILED','SKIPPED_KNOWN','NOT_INSPECTED')),
    files_changed INTEGER NOT NULL DEFAULT 0,
    files_inspected INTEGER NOT NULL DEFAULT 0,
    fully_covered INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id, repo_id, commit_sha)
);

-- File-level details for each commit
CREATE TABLE IF NOT EXISTS run_files(
    run_id INTEGER NOT NULL,
    repo_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    path TEXT NOT NULL,
    previous_path TEXT,
    change_type TEXT NOT NULL,
    tier INTEGER NOT NULL CHECK(tier BETWEEN 0 AND 5),
    reasons_json TEXT NOT NULL,
    retrieval TEXT NOT NULL CHECK(retrieval IN ('patch','blob','local_git','none')),
    size_bytes INTEGER,
    scan_status TEXT NOT NULL CHECK(scan_status IN ('ANALYZED','ESCALATED_ANALYZED','SKIPPED','FAILED')),
    skip_class TEXT CHECK(skip_class IS NULL OR skip_class IN ('POLICY','LIMIT')),
    skip_reason TEXT,
    escalation_reason TEXT,
    lines_mapped INTEGER NOT NULL DEFAULT 1,
    candidates INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(run_id, repo_id, commit_sha, path),
    FOREIGN KEY(run_id, repo_id, commit_sha) REFERENCES run_commits(run_id, repo_id, commit_sha)
);

-- Coverage events tracking exceptional conditions
CREATE TABLE IF NOT EXISTS coverage_events(
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
    kind TEXT NOT NULL CHECK(kind IN ('REWRITE','CHECKPOINT_NOT_REACHED','RENAMED','DEFAULT_BRANCH_CHANGED','UNAVAILABLE','ARCHIVED','ACCESS_CHANGED','REPO_CAP','FILE_CAP','OTHER')),
    detail TEXT CHECK(detail IS NULL OR length(detail)<=300),
    created_at TEXT NOT NULL
);

-- Add new columns to existing tables
ALTER TABLE scan_runs ADD COLUMN config_json TEXT;
ALTER TABLE scan_runs ADD COLUMN strategy_version TEXT;

ALTER TABLE repositories ADD COLUMN default_branch TEXT;
ALTER TABLE repositories ADD COLUMN archived INTEGER;

ALTER TABLE run_repositories ADD COLUMN outcome TEXT CHECK(outcome IS NULL OR outcome IN ('COMPLETED','PARTIAL','FAILED','NOT_STARTED','SKIPPED','NO_RELEVANT_ACTIVITY'));
ALTER TABLE run_repositories ADD COLUMN queue_position INTEGER;
ALTER TABLE run_repositories ADD COLUMN selection_reason TEXT;
ALTER TABLE run_repositories ADD COLUMN pass_reached TEXT CHECK(pass_reached IS NULL OR pass_reached IN ('A','B'));
ALTER TABLE run_repositories ADD COLUMN requests_used INTEGER NOT NULL DEFAULT 0;
ALTER TABLE run_repositories ADD COLUMN request_cap INTEGER;
ALTER TABLE run_repositories ADD COLUMN full_name_at_scan TEXT;
ALTER TABLE run_repositories ADD COLUMN discovery_source TEXT;
ALTER TABLE run_repositories ADD COLUMN ref_name TEXT;
ALTER TABLE run_repositories ADD COLUMN checkpoint_before TEXT;
ALTER TABLE run_repositories ADD COLUMN checkpoint_after TEXT;
ALTER TABLE run_repositories ADD COLUMN commits_remaining INTEGER;
ALTER TABLE run_repositories ADD COLUMN findings_high INTEGER NOT NULL DEFAULT 0;
ALTER TABLE run_repositories ADD COLUMN findings_medium INTEGER NOT NULL DEFAULT 0;
ALTER TABLE run_repositories ADD COLUMN low_candidates INTEGER NOT NULL DEFAULT 0;
ALTER TABLE run_repositories ADD COLUMN next_action TEXT;

ALTER TABLE findings ADD COLUMN ref_name TEXT;
ALTER TABLE findings ADD COLUMN masked_context TEXT CHECK(masked_context IS NULL OR length(masked_context)<=2400);
ALTER TABLE findings ADD COLUMN context_start_line INTEGER;
ALTER TABLE findings ADD COLUMN source_kind TEXT CHECK(source_kind IS NULL OR source_kind IN ('patch','blob','local_git'));
ALTER TABLE findings ADD COLUMN evidence_detail_json TEXT;
ALTER TABLE findings ADD COLUMN discovered_at TEXT;
ALTER TABLE findings ADD COLUMN scanned_at TEXT;

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_run_files_run ON run_files(run_id, repo_id);
CREATE INDEX IF NOT EXISTS idx_coverage_events_run ON coverage_events(run_id, repo_id);
