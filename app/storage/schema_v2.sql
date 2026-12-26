-- Schema v2 migration for V4 History Investigation
-- Apply each statement with a separate execute() in ONE transaction

CREATE TABLE investigations(
  investigation_id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  ref TEXT NOT NULL,
  head_sha TEXT NOT NULL CHECK(length(head_sha)=40),
  status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','PARTIAL','FAILED','INTERRUPTED')),
  started_at TEXT NOT NULL,
  finished_at TEXT,
  total_commits INTEGER,
  commits_scanned INTEGER NOT NULL DEFAULT 0,
  commits_failed INTEGER NOT NULL DEFAULT 0,
  oldest_sha_scanned TEXT,
  newest_sha_scanned TEXT,
  reached_root INTEGER NOT NULL DEFAULT 0,
  is_shallow INTEGER NOT NULL DEFAULT 0,
  limit_hit TEXT NOT NULL DEFAULT 'NONE' CHECK(limit_hit IN ('NONE','MAX_COMMITS','MAX_DAYS','MAX_SECONDS','ERROR')),
  baseline_files_scanned INTEGER NOT NULL DEFAULT 0,
  baseline_skipped_size INTEGER NOT NULL DEFAULT 0,
  baseline_skipped_binary INTEGER NOT NULL DEFAULT 0,
  baseline_skipped_other INTEGER NOT NULL DEFAULT 0,
  head_scan_truncated INTEGER NOT NULL DEFAULT 0,
  scope TEXT NOT NULL DEFAULT 'full' CHECK(scope IN ('full','paths')),
  paths_json TEXT,
  max_commits INTEGER,
  max_days INTEGER,
  max_seconds INTEGER,
  max_file_kb INTEGER,
  max_tree_files INTEGER,
  detector_hash TEXT NOT NULL
);

CREATE TABLE exposures(
  exposure_id INTEGER PRIMARY KEY AUTOINCREMENT,
  investigation_id INTEGER NOT NULL REFERENCES investigations(investigation_id),
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  ref TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('currently_exposed','historically_exposed','unknown')),
  first_seen_commit TEXT,
  first_seen_is_lower_bound INTEGER NOT NULL DEFAULT 0,
  last_seen_commit TEXT,
  present_at_head INTEGER NOT NULL DEFAULT 0,
  head_sha TEXT NOT NULL,
  head_path TEXT,
  head_line INTEGER,
  locations INTEGER NOT NULL DEFAULT 0,
  max_level TEXT NOT NULL CHECK(max_level IN ('LOW','MEDIUM','HIGH')),
  superseded INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX idx_exposures_state ON exposures(state, superseded);

ALTER TABLE findings ADD COLUMN exposure_id INTEGER REFERENCES exposures(exposure_id);

ALTER TABLE findings ADD COLUMN origin TEXT NOT NULL DEFAULT 'diff';

CREATE INDEX idx_findings_exposure ON findings(exposure_id);
