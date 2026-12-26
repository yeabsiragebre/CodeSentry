-- Schema v8: human-reviewed, redacted security disclosure drafts.
CREATE TABLE disclosure_drafts (
    draft_id INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id INTEGER NOT NULL UNIQUE REFERENCES findings(finding_id),
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
    status TEXT NOT NULL DEFAULT 'DRAFT'
        CHECK(status IN ('DRAFT', 'APPROVED', 'REJECTED', 'SUPPRESSED')),
    channel_type TEXT NOT NULL DEFAULT 'UNRESOLVED'
        CHECK(channel_type IN (
            'UNRESOLVED', 'SECURITY_POLICY', 'SECURITY_TXT',
            'GITHUB_PRIVATE_REPORTING', 'AUTHORIZED_SECURITY_CONTACT', 'NOT_CONTACTABLE'
        )),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reviewer TEXT,
    reviewed_at TEXT,
    rationale TEXT CHECK(rationale IS NULL OR length(rationale) <= 500)
);

CREATE INDEX idx_disclosure_drafts_status
    ON disclosure_drafts(status, draft_id);
CREATE INDEX idx_disclosure_drafts_repo
    ON disclosure_drafts(repo_id, status);

CREATE TABLE disclosure_review_actions (
    action_id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL REFERENCES disclosure_drafts(draft_id),
    actor TEXT NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('APPROVED', 'REJECTED', 'SUPPRESSED')),
    old_status TEXT NOT NULL,
    new_status TEXT NOT NULL,
    channel_type TEXT NOT NULL,
    rationale TEXT NOT NULL CHECK(length(rationale) <= 500),
    created_at TEXT NOT NULL
);

CREATE TABLE disclosure_suppressions (
    suppression_id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
    actor TEXT NOT NULL,
    reason TEXT NOT NULL CHECK(length(reason) <= 500),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX idx_disclosure_active_repo_suppression
    ON disclosure_suppressions(repo_id) WHERE active = 1;

CREATE TABLE disclosure_suppression_actions (
    action_id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
    actor TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('SUPPRESSED', 'UNSUPPRESSED')),
    reason TEXT NOT NULL CHECK(length(reason) <= 500),
    created_at TEXT NOT NULL
);
