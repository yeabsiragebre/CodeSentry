-- Schema v15: keep separate same-line findings distinct by source column.
CREATE TABLE findings_v15 (
  finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
  repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
  commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
  path TEXT NOT NULL,
  previous_path TEXT,
  line_start INTEGER NOT NULL CHECK(line_start>=1),
  line_end INTEGER NOT NULL CHECK(line_end>=line_start),
  column_start INTEGER NOT NULL DEFAULT 0 CHECK(column_start>=0),
  variable_name TEXT,
  extraction_method TEXT,
  level TEXT NOT NULL CHECK(level IN ('LOW','MEDIUM','HIGH')),
  score REAL NOT NULL CHECK(score>=0 AND score<=100),
  rule_version TEXT NOT NULL,
  detector_hash TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new'
    CHECK(status IN ('new','likely_true_positive','false_positive','resolved','reopened')),
  first_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
  last_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
  created_at TEXT NOT NULL,
  exposure_id INTEGER REFERENCES exposures(exposure_id),
  origin TEXT NOT NULL DEFAULT 'diff',
  ref_name TEXT,
  masked_context TEXT CHECK(masked_context IS NULL OR length(masked_context)<=2400),
  context_start_line INTEGER,
  source_kind TEXT CHECK(source_kind IS NULL OR source_kind IN ('patch','blob','local_git')),
  evidence_detail_json TEXT,
  discovered_at TEXT,
  scanned_at TEXT,
  UNIQUE(repo_id, commit_sha, path, line_start, line_end, column_start)
);

INSERT INTO findings_v15 (
  finding_id, repo_id, commit_sha, path, previous_path, line_start, line_end,
  column_start, variable_name, extraction_method, level, score, rule_version,
  detector_hash, evidence_json, status, first_seen_run, last_seen_run, created_at,
  exposure_id, origin, ref_name, masked_context, context_start_line, source_kind,
  evidence_detail_json, discovered_at, scanned_at
)
SELECT finding_id, repo_id, commit_sha, path, previous_path, line_start, line_end,
       0, variable_name, extraction_method, level, score, rule_version,
       detector_hash, evidence_json, status, first_seen_run, last_seen_run, created_at,
       exposure_id, origin, ref_name, masked_context, context_start_line, source_kind,
       evidence_detail_json, discovered_at, scanned_at
FROM findings;

DROP TABLE findings;
ALTER TABLE findings_v15 RENAME TO findings;
CREATE INDEX idx_findings_level_status ON findings(level, status);
CREATE INDEX idx_findings_repo ON findings(repo_id);
CREATE INDEX idx_findings_exposure ON findings(exposure_id);
