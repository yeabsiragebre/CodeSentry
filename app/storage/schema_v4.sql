-- Schema v4: Credential verification (V5.3)
-- Creates tables for credential verification tracking and history

-- Unique credentials with fingerprints (no raw values)
CREATE TABLE IF NOT EXISTS credentials(
    credential_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,
    provider TEXT,
    secret_type TEXT,
    triage_result TEXT NOT NULL CHECK(triage_result IN ('high_confidence','medium_confidence','low_confidence','inconclusive','filtered')),
    triage_confidence REAL NOT NULL DEFAULT 0.0,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    total_occurrences INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

-- Credential occurrences in commits
CREATE TABLE IF NOT EXISTS credential_occurrences(
    occurrence_id INTEGER PRIMARY KEY AUTOINCREMENT,
    credential_id TEXT NOT NULL REFERENCES credentials(credential_id),
    repository TEXT NOT NULL,
    commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
    commit_url TEXT NOT NULL,
    commit_timestamp TEXT NOT NULL,
    file_path TEXT NOT NULL,
    line_number INTEGER,
    line_type TEXT NOT NULL CHECK(line_type IN ('added','removed')),
    detected_provider TEXT,
    detection_score REAL NOT NULL,
    positive_evidence_json TEXT,
    present_at_head INTEGER,
    finding_id INTEGER,
    created_at TEXT NOT NULL
);

-- Verification attempts and results
CREATE TABLE IF NOT EXISTS verifications(
    verification_id INTEGER PRIMARY KEY AUTOINCREMENT,
    credential_id TEXT NOT NULL REFERENCES credentials(credential_id),
    provider TEXT NOT NULL,
    verification_timestamp TEXT NOT NULL,
    tested_endpoint TEXT NOT NULL,
    http_status INTEGER,
    provider_error_code TEXT,
    status TEXT NOT NULL CHECK(status IN ('ALIVE','REVOKED','RESTRICTED','EXPIRED','DISABLED','NOT_ACCEPTED','QUOTA_OR_BILLING_BLOCKED','PERMISSION_RESTRICTED','API_OR_PROJECT_RESTRICTED','RATE_LIMITED','NETWORK_ERROR','UNKNOWN')),
    explanation TEXT NOT NULL,
    raw_error_message TEXT,
    verification_method TEXT NOT NULL DEFAULT 'curl',
    request_timeout INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

-- Verification runs
CREATE TABLE IF NOT EXISTS verification_runs(
    run_id TEXT PRIMARY KEY,
    scan_id TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    total_commits_examined INTEGER NOT NULL DEFAULT 0,
    total_extracted_findings INTEGER NOT NULL DEFAULT 0,
    total_unique_credentials INTEGER NOT NULL DEFAULT 0,
    total_duplicate_occurrences INTEGER NOT NULL DEFAULT 0,
    total_locally_assessed INTEGER NOT NULL DEFAULT 0,
    total_verification_requests INTEGER NOT NULL DEFAULT 0,
    total_alive INTEGER NOT NULL DEFAULT 0,
    total_revoked INTEGER NOT NULL DEFAULT 0,
    total_restricted INTEGER NOT NULL DEFAULT 0,
    total_expired INTEGER NOT NULL DEFAULT 0,
    total_disabled INTEGER NOT NULL DEFAULT 0,
    total_not_accepted INTEGER NOT NULL DEFAULT 0,
    total_quota_or_billing_blocked INTEGER NOT NULL DEFAULT 0,
    total_permission_restricted INTEGER NOT NULL DEFAULT 0,
    total_api_or_project_restricted INTEGER NOT NULL DEFAULT 0,
    total_rate_limited INTEGER NOT NULL DEFAULT 0,
    total_network_error INTEGER NOT NULL DEFAULT 0,
    total_unknown INTEGER NOT NULL DEFAULT 0,
    provider_stats_json TEXT,
    created_at TEXT NOT NULL
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_credentials_fingerprint ON credentials(fingerprint);
CREATE INDEX IF NOT EXISTS idx_credentials_provider ON credentials(provider);
CREATE INDEX IF NOT EXISTS idx_credential_occurrences_credential ON credential_occurrences(credential_id);
CREATE INDEX IF NOT EXISTS idx_credential_occurrences_commit ON credential_occurrences(repository, commit_sha);
CREATE INDEX IF NOT EXISTS idx_verifications_credential ON verifications(credential_id);
CREATE INDEX IF NOT EXISTS idx_verifications_status ON verifications(status);
CREATE INDEX IF NOT EXISTS idx_verifications_timestamp ON verifications(verification_timestamp);
CREATE INDEX IF NOT EXISTS idx_verification_runs_scan ON verification_runs(scan_id);
