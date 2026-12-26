-- Schema v9: per-draft SMTP submission history without recipient addresses.
CREATE TABLE disclosure_delivery_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL REFERENCES disclosure_drafts(draft_id),
    status TEXT NOT NULL CHECK(status IN ('PENDING', 'SUBMITTED', 'FAILED')),
    channel_type TEXT NOT NULL CHECK(channel_type IN (
        'SECURITY_POLICY', 'SECURITY_TXT', 'AUTHORIZED_SECURITY_CONTACT'
    )),
    operator TEXT NOT NULL CHECK(length(operator) BETWEEN 1 AND 120),
    failure_category TEXT CHECK(failure_category IS NULL OR length(failure_category) <= 80),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX idx_disclosure_delivery_draft
    ON disclosure_delivery_attempts(draft_id, attempt_id);
CREATE UNIQUE INDEX idx_disclosure_one_pending_delivery
    ON disclosure_delivery_attempts(draft_id) WHERE status = 'PENDING';
CREATE INDEX idx_disclosure_delivery_status
    ON disclosure_delivery_attempts(status, updated_at);
