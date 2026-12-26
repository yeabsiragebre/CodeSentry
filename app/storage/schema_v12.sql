-- Schema v12: V8 identity and authorization foundation.
-- Stable provider account IDs, verified emails, repository authorizations,
-- consents, audit events, and API keys for the separate web application.

CREATE TABLE v8_users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE CHECK(length(username) BETWEEN 3 AND 64),
    display_name TEXT CHECK(length(display_name) BETWEEN 1 AND 120),
    is_operator INTEGER NOT NULL DEFAULT 0 CHECK(is_operator IN (0, 1)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE v8_identities (
    identity_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK(provider IN ('google', 'github')),
    provider_user_id TEXT NOT NULL,
    provider_email TEXT CHECK(length(provider_email) BETWEEN 3 AND 320),
    linked_at TEXT NOT NULL,
    UNIQUE(provider, provider_user_id)
);

CREATE TABLE v8_verified_emails (
    email_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    email TEXT NOT NULL UNIQUE CHECK(length(email) BETWEEN 3 AND 320),
    verified_at TEXT NOT NULL,
    verification_token TEXT NOT NULL UNIQUE,
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE v8_repository_authorizations (
    auth_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    repo_id TEXT NOT NULL REFERENCES repositories(repo_id) ON DELETE CASCADE,
    authorized_at TEXT NOT NULL,
    authorized_by TEXT,
    scope TEXT NOT NULL DEFAULT 'read' CHECK(scope IN ('read', 'write', 'admin')),
    UNIQUE(user_id, repo_id)
);

CREATE TABLE v8_consents (
    consent_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL CHECK(length(fingerprint) = 64),
    consent_type TEXT NOT NULL CHECK(consent_type IN ('verification', 'disclosure', 'data_processing')),
    granted_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
    UNIQUE(user_id, fingerprint, consent_type)
);

CREATE TABLE v8_audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES v8_users(user_id) ON DELETE SET NULL,
    actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 120),
    action TEXT NOT NULL CHECK(length(action) BETWEEN 1 AND 100),
    resource TEXT NOT NULL CHECK(length(resource) BETWEEN 1 AND 200),
    details TEXT CHECK(length(details) <= 2000),
    created_at TEXT NOT NULL,
    ip_address TEXT CHECK(length(ip_address) BETWEEN 7 AND 45),
    user_agent TEXT CHECK(length(user_agent) <= 500)
);

CREATE TABLE v8_api_keys (
    key_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 100),
    key_prefix TEXT NOT NULL UNIQUE CHECK(length(key_prefix) = 12),
    key_hash TEXT NOT NULL CHECK(length(key_hash) = 64),
    scopes TEXT NOT NULL DEFAULT 'read' CHECK(length(scopes) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL,
    last_used_at TEXT,
    expires_at TEXT,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
);

CREATE INDEX idx_v8_identities_provider ON v8_identities(provider, provider_user_id);
CREATE INDEX idx_v8_verified_emails_email ON v8_verified_emails(email);
CREATE INDEX idx_v8_repo_auth_user ON v8_repository_authorizations(user_id, repo_id);
CREATE INDEX idx_v8_repo_auth_repo ON v8_repository_authorizations(repo_id, user_id);
CREATE INDEX idx_v8_consents_fingerprint ON v8_consents(fingerprint, active);
CREATE INDEX idx_v8_audit_events_user ON v8_audit_events(user_id, created_at);
CREATE INDEX idx_v8_audit_events_action ON v8_audit_events(action, created_at);
CREATE INDEX idx_v8_api_keys_user ON v8_api_keys(user_id, active);
