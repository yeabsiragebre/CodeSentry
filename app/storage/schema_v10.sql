-- Schema v10: persist recipient-level outcomes for disclosure email attempts.
CREATE TABLE disclosure_delivery_recipients (
    recipient_id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES disclosure_delivery_attempts(attempt_id),
    email TEXT NOT NULL CHECK(length(email) BETWEEN 3 AND 320),
    source TEXT NOT NULL CHECK(source IN (
        'SECURITY.md', 'security.txt', 'github_api_owner_email'
    )),
    status TEXT NOT NULL CHECK(status IN ('PENDING', 'SUBMITTED', 'FAILED', 'UNCERTAIN')),
    failure_category TEXT CHECK(failure_category IS NULL OR length(failure_category) <= 100),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(attempt_id, email)
);

CREATE INDEX idx_disclosure_delivery_recipients_attempt
    ON disclosure_delivery_recipients(attempt_id, recipient_id);
CREATE INDEX idx_disclosure_delivery_recipients_email
    ON disclosure_delivery_recipients(email, updated_at);
