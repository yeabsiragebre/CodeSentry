CREATE TABLE repositories(
  repo_id TEXT PRIMARY KEY,
  full_name TEXT NOT NULL,
  source_type TEXT NOT NULL CHECK(source_type IN ('github_public','github_authorized','local')),
  html_url TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);

CREATE TABLE scan_runs(
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  source TEXT NOT NULL CHECK(source IN ('local','github_rest','github_search')),
  status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','PARTIAL','FAILED','INTERRUPTED')),
  window_start TEXT,
  window_end TEXT,
  repos_discovered INTEGER NOT NULL DEFAULT 0,
  budget_cap INTEGER,
  requests_sent INTEGER NOT NULL DEFAULT 0,
  probe_requests INTEGER NOT NULL DEFAULT 0,
  stop_reason TEXT,
  detector_hash TEXT NOT NULL,
  rule_version TEXT,
  schema_version INTEGER NOT NULL
);

CREATE TABLE run_repositories(
  run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  status TEXT NOT NULL CHECK(status IN ('COMPLETED','PARTIAL','FAILED','NOT_STARTED','BUDGET_EXHAUSTED')),
  reason TEXT,
  commits_planned INTEGER NOT NULL DEFAULT 0,
  commits_inspected INTEGER NOT NULL DEFAULT 0,
  commits_skipped_known INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(run_id, repo_id)
);

CREATE TABLE commits_processed(
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
  run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
  status TEXT NOT NULL CHECK(status IN ('COMPLETED','FAILED')),
  unresolved_files INTEGER NOT NULL DEFAULT 0,
  findings_count INTEGER NOT NULL DEFAULT 0,
  processed_at TEXT NOT NULL,
  detector_hash TEXT NOT NULL,
  PRIMARY KEY(repo_id, commit_sha)
);

CREATE TABLE checkpoints(
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  ref TEXT NOT NULL,
  last_sha TEXT NOT NULL CHECK(length(last_sha)=40),
  updated_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
  updated_at TEXT NOT NULL,
  PRIMARY KEY(repo_id, ref)
);

CREATE TABLE findings(
  finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
  path TEXT NOT NULL,
  previous_path TEXT,
  line_start INTEGER NOT NULL CHECK(line_start>=1),
  line_end INTEGER NOT NULL CHECK(line_end>=line_start),
  variable_name TEXT,
  extraction_method TEXT,
  level TEXT NOT NULL CHECK(level IN ('LOW','MEDIUM','HIGH')),
  score REAL NOT NULL CHECK(score>=0 AND score<=100),
  rule_version TEXT NOT NULL,
  detector_hash TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','likely_true_positive','false_positive','resolved','reopened')),
  first_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
  last_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
  created_at TEXT NOT NULL,
  UNIQUE(repo_id, commit_sha, path, line_start, line_end)
);

CREATE TABLE review_actions(
  action_id INTEGER PRIMARY KEY AUTOINCREMENT,
  finding_id INTEGER NOT NULL REFERENCES findings(finding_id),
  old_status TEXT NOT NULL,
  new_status TEXT NOT NULL,
  note TEXT CHECK(note IS NULL OR length(note)<=500),
  created_at TEXT NOT NULL
);

CREATE INDEX idx_findings_level_status ON findings(level, status);
CREATE INDEX idx_findings_repo ON findings(repo_id);
CREATE INDEX idx_commits_run ON commits_processed(run_id);
