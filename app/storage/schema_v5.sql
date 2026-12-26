-- Schema v5: complete run-level commit provenance.
ALTER TABLE run_commits ADD COLUMN commit_url TEXT;
ALTER TABLE run_commits ADD COLUMN discovery_source TEXT NOT NULL DEFAULT 'unknown';
