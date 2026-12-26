-- Schema v17: owner-claimed repository access and redacted verification audit.

ALTER TABLE v8_identities ADD COLUMN provider_username TEXT;
CREATE INDEX idx_v8_identity_username
    ON v8_identities(provider, provider_username);

CREATE TABLE v8_verification_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 80),
    status TEXT NOT NULL CHECK(length(status) BETWEEN 1 AND 40),
    http_status INTEGER CHECK(http_status BETWEEN 100 AND 599),
    created_at TEXT NOT NULL
);

CREATE INDEX idx_v8_verification_attempts_repo
    ON v8_verification_attempts(repo_id, created_at);
CREATE INDEX idx_v8_verification_attempts_user
    ON v8_verification_attempts(user_id, created_at);
