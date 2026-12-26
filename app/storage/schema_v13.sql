-- Schema v13: V8 sessions, rate limiting, and operator controls.
-- Session management, per-endpoint rate limits, emergency stop, and scheduler state.

CREATE TABLE v8_sessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES v8_users(user_id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash) = 64),
    created_at TEXT NOT NULL,
    last_accessed_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip_address TEXT CHECK(length(ip_address) BETWEEN 7 AND 45),
    user_agent TEXT CHECK(length(user_agent) <= 500),
    revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0, 1))
);

CREATE TABLE v8_rate_limits (
    limit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL CHECK(length(identifier) BETWEEN 1 AND 200),
    endpoint TEXT NOT NULL CHECK(length(endpoint) BETWEEN 1 AND 200),
    window_start TEXT NOT NULL,
    request_count INTEGER NOT NULL DEFAULT 0 CHECK(request_count >= 0),
    blocked_until TEXT,
    UNIQUE(identifier, endpoint, window_start)
);

CREATE INDEX idx_v8_rate_limits_window ON v8_rate_limits(identifier, endpoint, window_start);

CREATE TABLE v8_emergency_stop (
    stop_id INTEGER PRIMARY KEY CHECK(stop_id = 1),
    active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0, 1)),
    reason TEXT CHECK(length(reason) <= 1000),
    activated_by TEXT,
    activated_at TEXT,
    deactivated_by TEXT,
    deactivated_at TEXT
);

CREATE TABLE v8_scheduler_state (
    state_id INTEGER PRIMARY KEY CHECK(state_id = 1),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    interval_minutes INTEGER NOT NULL DEFAULT 15 CHECK(interval_minutes BETWEEN 5 AND 1440),
    hours_lookback INTEGER NOT NULL DEFAULT 3 CHECK(hours_lookback BETWEEN 1 AND 720),
    max_seconds INTEGER NOT NULL DEFAULT 7200 CHECK(max_seconds BETWEEN 30 AND 86400),
    workers INTEGER NOT NULL DEFAULT 16 CHECK(workers BETWEEN 1 AND 64),
    pages_start INTEGER NOT NULL DEFAULT 1 CHECK(pages_start BETWEEN 1 AND 50),
    pages_end INTEGER NOT NULL DEFAULT 10 CHECK(pages_end BETWEEN 1 AND 50),
    per_page INTEGER NOT NULL DEFAULT 100 CHECK(per_page BETWEEN 1 AND 100),
    last_run_at TEXT,
    next_run_at TEXT,
    updated_by TEXT,
    updated_at TEXT
);

INSERT INTO v8_emergency_stop (stop_id, active, reason) VALUES (1, 0, NULL);
INSERT INTO v8_scheduler_state (state_id, enabled, interval_minutes, hours_lookback, max_seconds, workers, pages_start, pages_end, per_page) VALUES (1, 0, 15, 3, 7200, 16, 1, 10, 100);

CREATE INDEX idx_v8_sessions_user ON v8_sessions(user_id, revoked);
CREATE INDEX idx_v8_sessions_expires ON v8_sessions(expires_at);
