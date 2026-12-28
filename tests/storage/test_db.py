"""Tests for database connection and migration."""

import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.storage import db
from app.storage.versions import DB_SCHEMA_VERSION


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "postgresql://user:password@host/db?sslmode=require&channel_binding=%22require%22",
            "postgresql://user:password@host/db?sslmode=require&channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=require%0D%0A",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%22require%0D%0A%22",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%22require%22%0A%22",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%E2%80%9Crequire%E2%80%9D",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%2522require%2522",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%252522require%252522",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=%5C%22require%5C%22",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
        (
            "postgresql://user:password@host/db?CHANNEL_BINDING=%22PREFER%22",
            "postgresql://user:password@host/db?channel_binding=prefer",
        ),
        (
            "'postgresql://user:password@host/db?channel_binding=prefer'",
            "postgresql://user:password@host/db?channel_binding=prefer",
        ),
        (
            "postgresql://user:password@host/db?channel_binding=require",
            "postgresql://user:password@host/db?channel_binding=require",
        ),
    ],
)
def test_normalize_postgres_dsn_cleans_channel_binding_copy_artifacts(
    source: str, expected: str
) -> None:
    assert db.normalize_postgres_dsn(source) == expected


def test_normalize_postgres_dsn_rejects_invalid_channel_binding_without_echoing_dsn() -> None:
    with pytest.raises(ValueError, match="channel_binding must be") as raised:
        db.normalize_postgres_dsn(
            "postgresql://private-user:private-password@host/db?channel_binding=unknown"
        )

    assert "private-password" not in str(raised.value)


def test_normalize_postgres_dsn_keeps_strongest_duplicate_channel_binding() -> None:
    source = (
        "postgresql://user:password@host/db?sslmode=require"
        "&channel_binding=prefer&channel_binding=disable&channel_binding=require"
    )

    assert db.normalize_postgres_dsn(source) == (
        "postgresql://user:password@host/db?sslmode=require&channel_binding=require"
    )


def test_normalize_postgres_dsn_leaves_non_postgres_values_untouched() -> None:
    source = "sqlite:///tmp/codesentry.db?channel_binding=not-a-postgres-setting"

    assert db.normalize_postgres_dsn(source) == source


def test_database_lock_target_pairs_canonical_and_unpooled_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODESENTRY_DATABASE_URL", "postgresql://codesentry-pooled/db")
    monkeypatch.setenv("CODESENTRY_DATABASE_URL_UNPOOLED", "postgresql://codesentry-direct/db")
    monkeypatch.setenv("DATABASE_URL", "postgresql://legacy-pooled/db")
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://legacy-direct/db")

    assert db.database_lock_target("local.db") == "postgresql://codesentry-direct/db"


def test_database_lock_target_normalizes_unpooled_channel_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CODESENTRY_DATABASE_URL", "postgresql://codesentry-pooled/db")
    monkeypatch.setenv(
        "CODESENTRY_DATABASE_URL_UNPOOLED",
        "postgresql://codesentry-direct/db?channel_binding=%22require%22%0A",
    )

    assert (
        db.database_lock_target("local.db")
        == "postgresql://codesentry-direct/db?channel_binding=require"
    )


def test_database_pool_dsn_normalizes_pooled_channel_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "CODESENTRY_DATABASE_URL",
        "postgresql://codesentry-pooled/db?channel_binding=%22require%22%0A",
    )

    assert db._postgres_dsn() == "postgresql://codesentry-pooled/db?channel_binding=require"


def test_database_lock_target_falls_back_to_legacy_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "CODESENTRY_DATABASE_URL",
        "CODESENTRY_DATABASE_URL_UNPOOLED",
        "DATABASE_URL_UNPOOLED",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://legacy-pooled/db")

    assert db.database_lock_target("local.db") == "postgresql://legacy-pooled/db"


def test_database_lock_target_uses_local_path_without_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "CODESENTRY_DATABASE_URL",
        "CODESENTRY_DATABASE_URL_UNPOOLED",
        "DATABASE_URL",
        "DATABASE_URL_UNPOOLED",
    ):
        monkeypatch.delenv(name, raising=False)

    assert db.database_lock_target("local.db") == "local.db"


def test_connect_memory():
    """Test connecting to in-memory database."""
    conn = db.connect(None)
    assert conn is not None

    # Verify pragmas are set
    cursor = conn.execute("PRAGMA foreign_keys")
    assert cursor.fetchone()[0] == 1

    cursor = conn.execute("PRAGMA busy_timeout")
    assert cursor.fetchone()[0] == 5000

    conn.close()


def test_connect_file():
    """Test connecting to file database with WAL mode."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test.db"
        conn = db.connect(str(db_path))

        cursor = conn.execute("PRAGMA journal_mode")
        assert cursor.fetchone()[0].upper() == "WAL"

        conn.close()


def test_transaction_commit():
    """Test transaction commits on success."""
    conn = db.connect(None)
    conn.execute("CREATE TABLE test (id INTEGER PRIMARY KEY, val TEXT)")

    with db.transaction(conn):
        conn.execute("INSERT INTO test (val) VALUES (?)", ("value1",))

    cursor = conn.execute("SELECT COUNT(*) FROM test")
    assert cursor.fetchone()[0] == 1
    conn.close()


def test_transaction_rollback():
    """Test transaction rolls back on exception."""
    conn = db.connect(None)
    conn.execute("CREATE TABLE test (id INTEGER PRIMARY KEY, val TEXT)")

    with pytest.raises(ValueError):
        with db.transaction(conn):
            conn.execute("INSERT INTO test (val) VALUES (?)", ("value1",))
            raise ValueError("test error")

    cursor = conn.execute("SELECT COUNT(*) FROM test")
    assert cursor.fetchone()[0] == 0
    conn.close()


def test_current_version():
    """Test reading current schema version."""
    conn = db.connect(None)
    assert db.current_version(conn) == 0

    conn.execute("PRAGMA user_version = 5")
    assert db.current_version(conn) == 5
    conn.close()


def test_migrate_creates_tables():
    """Test migration creates all tables and sets version."""
    conn = db.connect(None)
    db.migrate(conn)

    assert db.current_version(conn) == DB_SCHEMA_VERSION

    # Verify tables exist
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in cursor.fetchall()]
    assert "repositories" in tables
    assert "scan_runs" in tables
    assert "run_repositories" in tables
    assert "commits_processed" in tables
    assert "checkpoints" in tables
    assert "findings" in tables
    assert "review_actions" in tables
    assert "investigations" in tables
    assert "exposures" in tables
    assert "v8_verification_attempts" in tables
    verification_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(v8_verification_attempts)")
    }
    assert {"finding_id", "result_email_state", "result_email_sent_at"} <= verification_columns
    finding_columns = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    assert "column_start" in finding_columns
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

    commit_columns = {row[1] for row in conn.execute("PRAGMA table_info(run_commits)").fetchall()}
    assert {"commit_url", "discovery_source", "committed_at", "parents_json"} <= commit_columns

    conn.close()


def test_migrate_idempotent():
    """Test migrating twice is a no-op."""
    conn = db.connect(None)
    db.migrate(conn)

    # Insert test data
    conn.execute(
        "INSERT INTO repositories (repo_id, full_name, source_type, first_seen_at, last_seen_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("test_id", "test/repo", "local", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
    )

    # Migrate again
    db.migrate(conn)

    # Verify data still exists
    cursor = conn.execute("SELECT COUNT(*) FROM repositories")
    assert cursor.fetchone()[0] == 1

    conn.close()


def test_migrate_refuses_higher_version():
    """Test migration refuses database with higher version."""
    conn = db.connect(None)
    conn.execute("PRAGMA user_version = 99")

    with pytest.raises(ValueError, match="higher than supported"):
        db.migrate(conn)

    conn.close()


def test_v15_migration_preserves_finding_ids_and_review_references():
    conn = db.connect(None)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(
            """
            CREATE TABLE repositories(repo_id TEXT PRIMARY KEY);
            CREATE TABLE scan_runs(run_id INTEGER PRIMARY KEY);
            CREATE TABLE exposures(exposure_id INTEGER PRIMARY KEY);
            CREATE TABLE findings(
                finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
                repo_id TEXT NOT NULL REFERENCES repositories(repo_id),
                commit_sha TEXT NOT NULL CHECK(length(commit_sha)=40),
                path TEXT NOT NULL, previous_path TEXT,
                line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
                variable_name TEXT, extraction_method TEXT,
                level TEXT NOT NULL, score REAL NOT NULL,
                rule_version TEXT NOT NULL, detector_hash TEXT NOT NULL,
                evidence_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
                first_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
                last_seen_run INTEGER NOT NULL REFERENCES scan_runs(run_id),
                created_at TEXT NOT NULL,
                exposure_id INTEGER REFERENCES exposures(exposure_id),
                origin TEXT NOT NULL DEFAULT 'diff', ref_name TEXT,
                masked_context TEXT, context_start_line INTEGER,
                source_kind TEXT, evidence_detail_json TEXT,
                discovered_at TEXT, scanned_at TEXT,
                UNIQUE(repo_id, commit_sha, path, line_start, line_end)
            );
            CREATE TABLE ai_finding_reviews(
                run_id INTEGER NOT NULL REFERENCES scan_runs(run_id),
                finding_id INTEGER NOT NULL REFERENCES findings(finding_id),
                PRIMARY KEY(run_id, finding_id)
            );
            CREATE TABLE v8_users(
                user_id INTEGER PRIMARY KEY
            );
            CREATE TABLE v8_identities(
                identity_id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES v8_users(user_id),
                provider TEXT NOT NULL,
                provider_user_id TEXT NOT NULL,
                provider_email TEXT,
                linked_at TEXT NOT NULL
            );
            INSERT INTO repositories VALUES ('123');
            INSERT INTO scan_runs VALUES (7);
            INSERT INTO findings (
                finding_id, repo_id, commit_sha, path, line_start, line_end,
                level, score, rule_version, detector_hash, evidence_json,
                first_seen_run, last_seen_run, created_at
            ) VALUES (41, '123', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
                     'settings.py', 4, 4, 'HIGH', 95, 'v1', 'hash', '{}', 7, 7, 'now');
            INSERT INTO ai_finding_reviews VALUES (7, 41);
            PRAGMA user_version = 14;
            """
        )
        conn.execute("PRAGMA foreign_keys = ON")

        db.migrate(conn)

        assert conn.execute("SELECT finding_id, column_start FROM findings").fetchall() == [(41, 0)]
        assert conn.execute("SELECT * FROM ai_finding_reviews").fetchall() == [(7, 41)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_foreign_keys_enforced():
    """Test foreign key constraints are enforced."""
    conn = db.connect(None)
    db.migrate(conn)

    # Try to insert finding for non-existent repository
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "unknown_repo",
                    "a" * 40,
                    "test.py",
                    1,
                    1,
                    "HIGH",
                    90.0,
                    "1.0",
                    "hash",
                    "[]",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    conn.close()


def test_check_constraints():
    """Test CHECK constraints reject invalid values."""
    conn = db.connect(None)
    db.migrate(conn)

    # Create required parent rows
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO repositories (repo_id, full_name, source_type, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("test_id", "test/repo", "local", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO scan_runs (started_at, source, status, detector_hash, schema_version) "
            "VALUES (?, ?, ?, ?, ?)",
            ("2026-01-01T00:00:00Z", "local", "COMPLETED", "hash", 1),
        )

    # Invalid status
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, status, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "test_id",
                    "a" * 40,
                    "test.py",
                    1,
                    1,
                    "HIGH",
                    90.0,
                    "1.0",
                    "hash",
                    "[]",
                    "INVALID_STATUS",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    # Invalid level
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "test_id",
                    "a" * 40,
                    "test.py",
                    1,
                    1,
                    "CRITICAL",
                    90.0,
                    "1.0",
                    "hash",
                    "[]",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    # Score > 100
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "test_id",
                    "a" * 40,
                    "test.py",
                    1,
                    1,
                    "HIGH",
                    101.0,
                    "1.0",
                    "hash",
                    "[]",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    # line_end < line_start
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "test_id",
                    "a" * 40,
                    "test.py",
                    10,
                    5,
                    "HIGH",
                    90.0,
                    "1.0",
                    "hash",
                    "[]",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    # SHA length != 40
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO findings (repo_id, commit_sha, path, line_start, line_end, "
                "level, score, rule_version, detector_hash, evidence_json, "
                "first_seen_run, last_seen_run, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "test_id",
                    "a" * 39,
                    "test.py",
                    1,
                    1,
                    "HIGH",
                    90.0,
                    "1.0",
                    "hash",
                    "[]",
                    1,
                    1,
                    "2026-01-01T00:00:00Z",
                ),
            )

    conn.close()
